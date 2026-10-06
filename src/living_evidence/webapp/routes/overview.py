"""Store overview -- the web equivalent of `LE status`."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from living_evidence.tools.state.io import load_state, state_path
from living_evidence.tools.state.ledger import next_action

router = APIRouter()


def store_dir(request: Request, slug: str) -> Path:
    store = request.app.state.stores_root / slug
    if not state_path(store).exists():
        raise HTTPException(404, f"no store named {slug!r}")
    return store


@router.get("/store/{slug}")
def overview(request: Request, slug: str):
    store = store_dir(request, slug)
    state = load_state(store)
    phases = [{"name": name, "status": p.status.value, "counts": p.counts, "last_run": p.last_run}
              for name, p in state.phases.items()]
    dashboard_path = store / "dashboard.html"
    review_paths = sorted(store.glob("review-*.html"))
    return request.app.state.templates.TemplateResponse(request, "store_overview.html", {
        "slug": slug, "active": "overview",
        "next_action": next_action(state),
        "protocol": state.protocol,
        "phases": phases,
        "has_dashboard": dashboard_path.exists(),
        "review_html": review_paths[0].name if review_paths else None,
        "checkpoint_count": len(state.checkpoints),
    })


@router.get("/store/{slug}/files/{filename}")
def serve_generated_file(request: Request, slug: str, filename: str):
    """Serve dashboard.html / review-<slug>.html straight from the store --
    both are pre-existing self-contained artifacts, not Jinja templates."""
    store = store_dir(request, slug)
    if "/" in filename or "\\" in filename or filename not in (
            "dashboard.html", f"protocol-{slug}.html", f"search-{slug}.html",
            *(p.name for p in store.glob("review-*.html"))):
        raise HTTPException(404, "no such file")
    path = store / filename
    if not path.is_file():
        raise HTTPException(404, "no such file")
    return FileResponse(path)


@router.get("/store/{slug}/api/claims-view")
def claims_view(request: Request, slug: str,
                granularity: str = "contrast_specific"):
    """Read-only API for the user-selected Claim view; storage never changes."""
    if granularity not in {"contrast_specific", "outcome_population"}:
        raise HTTPException(422, "invalid granularity")
    from living_evidence.tools.claims.hierarchy import view_projection
    from living_evidence.tools.schema.mdio import read_node
    store = store_dir(request, slug)
    claims = [read_node(path) for path in sorted((store / "claims").glob("c_*.json"))]
    return {"granularity": granularity, "scientific_storage_mutated": False,
            "items": view_projection(claims, granularity)}
