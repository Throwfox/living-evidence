"""Project-scoped terminology management and direct review saving."""
import json
from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import JSONResponse
from living_evidence.tools.review import terminology as service
from living_evidence.webapp.routes.stages import _store_dir
router=APIRouter()

def require_local(request):
    origin=request.headers.get('origin')
    if origin and origin.rstrip('/')!=str(request.base_url).rstrip('/'):
        raise HTTPException(403,'Save from the project application origin.')

@router.get('/store/{slug}/terminology')
def page(request:Request,slug:str):
    store=_store_dir(request,slug)
    from living_evidence.tools.review.generate import generate_review_html
    generate_review_html(store,slug)
    return request.app.state.templates.TemplateResponse(request,'terminology.html',
        {'slug':slug,'active':'normalize'})

@router.get('/store/{slug}/terminology/data')
def data(request:Request,slug:str):
    return service.catalog(_store_dir(request,slug))

@router.post('/store/{slug}/terminology/save')
async def save(request:Request,slug:str):
    require_local(request)
    try:return service.apply(_store_dir(request,slug),await request.json())
    except ValueError as exc:raise HTTPException(409,str(exc))

@router.get('/store/{slug}/terminology/export/{kind}')
def export(request:Request,slug:str,kind:str):
    if kind not in {'history','complete'}:raise HTTPException(404)
    d=service.catalog(_store_dir(request,slug))
    out={'project':slug,'revision':d['revision'],'scope':d['scope']}
    out.update({'history':d['history']} if kind=='history' else
               {'entries':d['entries'],'mappings':d['uses'],'decisions':d['decisions']})
    return JSONResponse(out,headers={'Content-Disposition':f'attachment; filename="terminology-{kind}-{slug}.json"','Cache-Control':'no-store'})

@router.post('/store/{slug}/review/save')
async def save_reviews(request:Request,slug:str):
    require_local(request)
    from living_evidence.tools.review.reviews_io import import_reviews
    from living_evidence.tools.review.overlay import Overlay
    from living_evidence.tools.review.reviews_io import reviews_path
    from living_evidence.tools.schema.mdio import read_node
    from living_evidence.tools.state.io import load_state,save_state
    from living_evidence.tools.state.ledger import record_review
    from living_evidence.tools.schema.cli import checkpoint_after
    from datetime import datetime,timezone
    import tempfile
    from pathlib import Path
    store=_store_dir(request,slug);body=await request.json()
    with service.LOCK:
        if body.get('revision')!=service.revision(store):raise HTTPException(409,'Project changed. Reload before saving. Export your drafts first if needed.')
        payload=body.get('reviews')
        if not isinstance(payload,dict):raise HTTPException(400,'Invalid review payload.')
        present={read_node(p).content_key for p in (store/'claims').glob('c_*.json')}
        from living_evidence.tools.review.identity import study_content_key
        studies={study_content_key(read_node(p).identifiers) for p in (store/'studies').glob('s_*.json')}
        if set(payload.get('claims',{}))-present or set(payload.get('studies',{}))-studies:
            raise HTTPException(409,'Reviews contain identities absent from this project.')
        try:
            with tempfile.TemporaryDirectory() as tmp:
                f=Path(tmp)/'reviews.json';f.write_text(json.dumps(payload))
                counts=import_reviews(str(store),str(f),slug=slug)
        except ValueError as exc:raise HTTPException(400,str(exc))
        state=load_state(store);now=datetime.now(timezone.utc).isoformat()
        rollup=Overlay.load(reviews_path(store,slug)).rollup(present)
        record_review(state,rollup,now=now);save_state(state,store)
        checkpoint_after(state,store,'reviews-import',config={'source':'direct-save'},counts=rollup,now=now)
        return {'saved':True,'counts':counts,'revision':service.revision(store)}
