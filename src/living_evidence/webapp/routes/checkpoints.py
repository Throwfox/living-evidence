"""List + restore checkpoints -- the web equivalent of `LE checkpoints` /
`LE checkpoint-restore`."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse

from living_evidence.tools.state.checkpoint import (
    checkpoint_dir, existing_versions, restore_checkpoint, snapshot_store,
)
from living_evidence.tools.state.io import load_state, save_state, state_path
from living_evidence.tools.state.ledger import next_checkpoint_version, record_checkpoint

router = APIRouter()


def _store_dir(request: Request, slug: str) -> Path:
    store = request.app.state.stores_root / slug
    if not state_path(store).exists():
        raise HTTPException(404, f"no store named {slug!r}")
    return store


@router.get("/store/{slug}/checkpoints")
def checkpoints_page(request: Request, slug: str, warning: str | None = None):
    store = _store_dir(request, slug)
    state = load_state(store)
    checkpoints = sorted(state.checkpoints, key=lambda c: (c.phase, -c.version))
    return request.app.state.templates.TemplateResponse(request, "checkpoints.html", {
        "slug": slug, "active": "checkpoints", "checkpoints": checkpoints, "warning": warning})


@router.post("/store/{slug}/checkpoints/restore")
def checkpoints_restore(request: Request, slug: str, phase: str = Form(...), version: int = Form(...),
                        next_url: str = Form("", alias="next")):
    store = _store_dir(request, slug)
    state = load_state(store)
    src = checkpoint_dir(store, phase, version)
    if not src.is_dir():
        raise HTTPException(404, f"no checkpoint {phase} v{version}")

    warning = None
    try:
        snap_state = load_state(src)
        if (state.protocol and snap_state.protocol
                and snap_state.protocol.version < state.protocol.version):
            warning = (f"restoring rolled back protocol v{state.protocol.version} "
                      f"to v{snap_state.protocol.version}")
    except (FileNotFoundError, ValueError):
        pass

    now = datetime.now(timezone.utc).isoformat()
    # on_disk read once, before the safety snapshot exists, so the version
    # recorded below is the one actually snapshotted.
    on_disk = existing_versions(store, phase)
    safety_version = next_checkpoint_version(state, phase, on_disk=on_disk)
    snapshot_store(store, phase, safety_version)
    prior_counts = dict(state.phases[phase].counts) if phase in state.phases else {}
    record_checkpoint(state, phase, config={"reason": "pre-restore-safety-net", "restoring_to": version},
                      counts=prior_counts, now=now, on_disk=on_disk)
    save_state(state, store)
    restore_checkpoint(store, phase, version)

    target = next_url or f"/store/{slug}/checkpoints"
    sep = "&" if "?" in target else "?"
    suffix = f"{sep}warning={quote(warning)}" if warning else ""
    return RedirectResponse(f"{target}{suffix}", status_code=303)
