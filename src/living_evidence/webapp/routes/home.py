"""Store picker + creation -- the web equivalent of `LE init`."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from living_evidence.tools.state.io import save_state, state_path
from living_evidence.tools.state.ledger import new_state

router = APIRouter()


def stores_root(request: Request) -> Path:
    root = request.app.state.stores_root
    root.mkdir(parents=True, exist_ok=True)
    return root


@router.get("/")
def home(request: Request):
    root = stores_root(request)
    slugs = sorted(p.name for p in root.iterdir() if p.is_dir())
    return request.app.state.templates.TemplateResponse(request, "home.html", {"slugs": slugs})


@router.post("/stores")
def create_store(request: Request, slug: str = Form(...), query: str = Form("")):
    store = stores_root(request) / slug
    if not state_path(store).exists():
        now = datetime.now(timezone.utc).isoformat()
        save_state(new_state(str(store), now=now, query=query or None), store)
    return RedirectResponse(f"/store/{slug}", status_code=303)
