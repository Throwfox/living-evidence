"""List + restore checkpoints -- the web equivalent of `LE checkpoints` /
`LE checkpoint-restore` -- plus a "restore and replay downstream" action that
chains the same stage-runner functions the individual pages use, in order,
under current settings (mirroring pipeline/refresh.py's chaining pattern)."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse

from living_evidence.tools.state.checkpoint import (
    checkpoint_dir, restore_checkpoint, snapshot_store, next_safe_version,
    reconcile_checkpoint_catalog)
from living_evidence.tools.state.io import load_state, save_state, state_path
from living_evidence.tools.state.ledger import next_checkpoint_version, record_checkpoint

router = APIRouter()

# Which stages run automatically after restoring a given phase, in order.
# `find` isn't itself replayable (it needs a query/retmax the user would have
# to resupply) -- restoring `find` still offers a downstream replay starting
# at `extract`, since nothing after find needs new input to re-run.
DOWNSTREAM_CHAIN: dict[str, list[str]] = {
    "find": ["extract", "fidelity", "normalize", "canonicalize", "mismatch", "dashboard"],
    "ingest": ["extract", "fidelity", "normalize", "canonicalize", "mismatch", "dashboard"],
    "extract": ["fidelity", "normalize", "canonicalize", "mismatch", "dashboard"],
    "reviews-import": ["fidelity", "normalize", "canonicalize", "mismatch", "dashboard"],
    "fidelity": ["normalize", "canonicalize", "mismatch", "dashboard"],
    "normalize": ["canonicalize", "mismatch", "dashboard"],
    "canonicalize": ["mismatch", "dashboard"],
    "mismatch": ["dashboard"],
}


def _store_dir(request: Request, slug: str) -> Path:
    store = request.app.state.stores_root / slug
    if not state_path(store).exists():
        raise HTTPException(404, f"no store named {slug!r}")
    return store


@router.get("/store/{slug}/checkpoints")
def checkpoints_page(request: Request, slug: str, warning: str | None = None,
                     restored_phase: str | None = None):
    store = _store_dir(request, slug)
    state = load_state(store)
    reconcile_checkpoint_catalog(store, state)
    checkpoints = sorted(state.checkpoints, key=lambda c: (c.phase, -c.version))
    return request.app.state.templates.TemplateResponse(request, "checkpoints.html", {
        "slug": slug, "project_name": state.project_name, "active": "checkpoints",
        "checkpoints": checkpoints, "warning": warning,
        "restored_phase": restored_phase,
        "downstream_of_restored": DOWNSTREAM_CHAIN.get(restored_phase, []) if restored_phase else []})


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
    safety_version = next_safe_version(store, phase, next_checkpoint_version(state, phase))
    snapshot_store(store, phase, safety_version)
    prior_counts = dict(state.phases[phase].counts) if phase in state.phases else {}
    record_checkpoint(state, phase, config={"reason": "pre-restore-safety-net", "restoring_to": version},
                      counts=prior_counts, now=now, version=safety_version)
    save_state(state, store)
    restore_checkpoint(store, phase, version)

    if next_url:
        target = next_url
    else:
        target = f"/store/{slug}/checkpoints?restored_phase={phase}"
    sep = "&" if "?" in target else "?"
    suffix = f"{sep}warning={quote(warning)}" if warning else ""
    return RedirectResponse(f"{target}{suffix}", status_code=303)


@router.post("/store/{slug}/checkpoints/replay")
def checkpoints_replay(request: Request, slug: str, phase: str = Form(...)):
    """Restore already happened (this is a separate, explicit follow-up step);
    run everything downstream of `phase` in order under current settings,
    reusing the same stage-runner functions the individual pages call --
    same chaining idea as pipeline/refresh.py, stop on first failure."""
    from living_evidence.webapp.routes import stages as stages_mod

    store = _store_dir(request, slug)
    chain = DOWNSTREAM_CHAIN.get(phase, [])
    runners = {
        "extract": lambda: stages_mod._run_extract(request, store),
        "normalize": lambda: stages_mod._run_normalize(request, store),
        "canonicalize": lambda: stages_mod._run_canonicalize(request, store),
        "mismatch": lambda: stages_mod._run_mismatch(request, store),
        "fidelity": lambda: stages_mod._run_fidelity(request, store),
        "dashboard": lambda: (None, stages_mod._run_dashboard(request, store)),
    }

    results = []
    for stage_name in chain:
        try:
            _, result = runners[stage_name]()
            results.append({"stage": stage_name, "status": "done", "result": result})
        except HTTPException as exc:
            results.append({"stage": stage_name, "status": "error", "error": exc.detail})
            break
        except Exception as exc:
            results.append({"stage": stage_name, "status": "error", "error": f"{type(exc).__name__}: {exc}"})
            break

    state = load_state(store)
    reconcile_checkpoint_catalog(store, state)
    checkpoints = sorted(state.checkpoints, key=lambda c: (c.phase, -c.version))
    return request.app.state.templates.TemplateResponse(request, "checkpoints.html", {
        "slug": slug, "project_name": state.project_name, "active": "checkpoints",
        "checkpoints": checkpoints, "warning": None,
        "restored_phase": None, "downstream_of_restored": [],
        "replay_result": {"from_phase": phase, "stages": results}})
