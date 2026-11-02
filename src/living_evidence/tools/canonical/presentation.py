"""Read-only presentation of saved canonical questions and exact run exclusions."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
from urllib.parse import urlencode
from living_evidence.tools.normalize.vocab import Vocab


def load(path, default=None):
    return json.loads(path.read_text()) if path.exists() else default


def input_fingerprint(store):
    h=hashlib.sha256()
    paths=[*sorted((store/'claims').glob('c_*.json')),
           *sorted((store/'studies').glob('s_*.json')),
           *sorted((store/'reviews').glob('*.json')),store/'_audit/terminology.json']
    for p in paths:
        if p.exists():h.update(str(p.relative_to(store)).encode());h.update(p.read_bytes())
    return h.hexdigest()


def question_context(store, state, params, run_result=None):
    claims={p.stem:load(p) for p in (store/'claims').glob('c_*.json')}
    studies={p.stem:load(p) for p in (store/'studies').glob('s_*.json')}
    saved=load(store/'canonicalization-report.json',{})
    formal=load(store/'formal-synthesis-status.json',{})
    phase=state.phases.get('aggregate')
    historical_result = None
    if not saved and phase:
        for event in reversed(state.lineage):
            if event.kind == 'aggregate' and event.date == phase.last_run:
                try:
                    candidate = json.loads(event.detail)
                    if isinstance(candidate, dict): historical_result = candidate
                except (TypeError, ValueError):
                    pass
                break
    result=run_result or saved.get('result') or historical_result or dict(phase.counts if phase else {})
    if not saved:
        result={**result,'normalization_override':formal.get('override'),
                'exclusion_counts':formal.get('exclusion_counts',{}),
                'excluded_claims':formal.get('excluded_claims',result.get('excluded_claims'))}
    meta={}
    dims={'population':'populations','intervention':'interventions','comparator':'comparators','outcome':'outcomes'}
    project=load(store/'_audit/terminology.json',{}).get('entries',{})
    for field,dim in dims.items():
        meta[field]={code:e.label for code,e in Vocab.load(dim).entries.items()}
        meta[field].update({e['code']:e['label'] for e in project.values() if e['dimension']==dim})
    def term(field,code):
        if not code:return 'Not specified'
        return meta[field].get(code,code)
    questions=[];quant_ids=set();narr_ids=set()
    for path in sorted((store/'canonical_question').glob('q_*.json')):
        q=load(path);key=q['key'];ids=list(dict.fromkeys([*q.get('answered_by',[]),*q.get('narrative_answered_by',[])]))
        quant_ids.update(q.get('answered_by',[]));narr_ids.update(q.get('narrative_answered_by',[]))
        q['terms']={f:term(f,key.get(f)) for f in dims}
        q['display_label']=f"{q['terms']['intervention']} vs {q['terms']['comparator']} → {q['terms']['outcome']} in {q['terms']['population']}"
        q['claim_ids']=ids
        q['study_count']=len({claims[c]['study_id'] for c in ids if c in claims})
        questions.append(q)
    status=params.get('status','all')
    if status not in {'all','provisional','validated'}:status='all'
    query=params.get('q','').strip()[:300]
    def contains(q):
        return query.casefold() in (' '.join([q['display_label'],q['question_id'],
            *[str(q['key'].get(f) or '') for f in dims],
            *[studies.get(claims.get(cid,{}).get('study_id'),{}).get('title','') for cid in q['claim_ids']]])).casefold()
    filtered=[q for q in questions if (status=='all' or q['status']==status) and contains(q)]
    try:page=max(1,int(params.get('page','1')))
    except ValueError:page=1
    pages=max(1,(len(filtered)+19)//20);page=min(page,pages)
    selected=next((q for q in questions if q['question_id']==params.get('question')),None)
    details=[]
    if selected:
        narrative=set(selected.get('narrative_answered_by',[]))
        for cid in selected['claim_ids']:
            c=claims.get(cid)
            if not c:
                details.append({'claim_id':cid,'missing':True});continue
            details.append({'claim_id':cid,'study_id':c['study_id'],
                'study_title':studies.get(c['study_id'],{}).get('title') or c['study_id'],
                'route':'Narrative' if cid in narrative else 'Quantitative',
                'finding':c.get('finding') or {},'code_status':c.get('code_status') or 'unknown'})
    exclusions=saved.get('excluded',[])
    reason=params.get('reason','')
    filtered_ex=[x for x in exclusions if not reason or x['reason']==reason]
    try:ep=max(1,int(params.get('expage','1')))
    except ValueError:ep=1
    eps=max(1,(len(filtered_ex)+19)//20);ep=min(ep,eps)
    def url(**changes):
        values={k:params[k] for k in ('q','status','page','question','reason','expage') if params.get(k)}
        values.update(changes)
        return '?'+urlencode({k:v for k,v in values.items() if v is not None})
    missing_refs=sum(cid not in claims for q in questions for cid in q['claim_ids'])
    reason_labels={
        'human_rejected':'Rejected in human review',
        'relevance:out_of_scope':'Outside the research scope',
        'relevance:uncertain':'Relevance to the research scope is uncertain',
        'content:insufficient_content':'Insufficient claim content',
        'verification:mismatch':'Extraction does not match the source',
        'verification:unsupported':'Insufficient supporting source evidence',
        'verification:unverified':'Source verification not completed',
        'verification:technical_failure':'Source verification service failed',
        'evidence:invalid_source_anchor':'Invalid source evidence anchor',
        'evidence:missing_valid_finding':'No valid source evidence for the finding',
        'normalization:required_pico_not_coded':'Required PICO codes are missing',
        'normalization:uncoded_outcome':'Outcome code is missing',
    }
    return {'question_view':{
        'reason_labels':reason_labels,
        'has_results':bool(questions or saved),'questions':filtered[(page-1)*20:page*20],
        'total':len(questions),'filtered_total':len(filtered),'query':query,'status':status,
        'page':page,'pages':pages,'url':url,'selected':selected,'claim_details':details,
        'provisional':sum(q['status']=='provisional' for q in questions),
        'validated':sum(q['status']=='validated' for q in questions),
        'quantitative':len(quant_ids),'narrative':len(narr_ids),'included':len(quant_ids|narr_ids),
        'single_claim_questions':sum(len(q['claim_ids'])==1 for q in questions),
        'excluded_count':result.get('excluded_claims'),
        'exclusion_counts':result.get('exclusion_counts',{}),'exclusion_records_available':bool(saved),
        'excluded':filtered_ex[(ep-1)*20:ep*20],'expage':ep,'expages':eps,'reason':reason,
        'result':result,'override':result.get('normalization_override') or formal.get('override'),
        'watermark':result.get('watermark') or formal.get('watermark'),
        'recorded_at':saved.get('created_at') or (phase.last_run if phase else None),'roles':saved.get('roles',[]),
        'stale':bool(saved and saved.get('input_fingerprint')!=input_fingerprint(store)),
        'legacy':bool(questions and not saved),'missing_references':missing_refs,
        'version':state.active_checkpoints.get('canonicalize'),
        'normalize_version':state.active_checkpoints.get('normalize'),
        'review_exists':(store/f'review-{store.name}.html').exists(),
    }}
