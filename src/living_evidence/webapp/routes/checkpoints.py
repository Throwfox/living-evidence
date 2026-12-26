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
from living_evidence.tools.state.ledger import (
    PhaseStatus, next_checkpoint_version, record_checkpoint,
)
from living_evidence.tools.state.materialized import (
    effective_phase, materialized_facts, reconcile_materialized_state,
)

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

# The checkpoint label records the furthest completed pipeline contract.  The
# snapshot itself always contains the whole current store.  Dashboard is a
# generated view rather than a checkpoint phase, so a store with a Dashboard
# resolves to its completed mismatch checkpoint contract.
FULL_CHECKPOINT_PHASES = (
    "mismatch", "aggregate", "normalize", "fidelity", "extract", "find",
)

CHECKPOINT_PHASE_LABELS = {
    "protocol": "Protocol",
    "find": "Find and screen",
    "extract": "Extract evidence",
    "fidelity": "Abstract check",
    "normalize": "Normalize terms",
    "aggregate": "Organize questions",
    "mismatch": "Compare evidence",
}


def _store_dir(request: Request, slug: str) -> Path:
    store = request.app.state.stores_root / slug
    if not state_path(store).exists():
        raise HTTPException(404, f"no store named {slug!r}")
    return store


def _full_checkpoint_phase(state, store: Path,
                           facts: dict[str, object] | None = None) -> str | None:
    """Return the furthest completed checkpoint contract for ``store``."""
    facts = facts or materialized_facts(store)
    for phase in FULL_CHECKPOINT_PHASES:
        if effective_phase(state, store, phase, facts).status == PhaseStatus.done:
            return phase
    if state.protocol is not None:
        return "protocol"
    return None


def _checkpoint_page_context(store: Path, state) -> dict[str, object]:
    facts = materialized_facts(store)
    phase = _full_checkpoint_phase(state, store, facts)
    return {
        "full_checkpoint_phase": phase,
        "full_checkpoint_phase_label": CHECKPOINT_PHASE_LABELS.get(
            phase or "", (phase or "Unavailable").replace("_", " ").title()),
        "full_checkpoint_facts": {
            "studies": int(facts.get("studies") or 0),
            "claims": int(facts.get("claims") or 0),
            "questions": int(facts.get("questions") or 0),
            "dashboard": bool(facts.get("dashboard")),
        },
    }


def _create_full_checkpoint(store: Path, reason: str) -> tuple[str, int]:
    """Freeze the complete current store and return its phase and version."""
    state = load_state(store)
    now = datetime.now(timezone.utc).isoformat()

    # Keep the ledger aligned with artifacts before freezing it.  This updates
    # status metadata and lineage only; scientific files remain unchanged.
    reconcile_materialized_state(store, state, now=now)
    save_state(state, store)
    facts = materialized_facts(store)
    phase = _full_checkpoint_phase(state, store, facts)
    if phase is None:
        raise ValueError("define a protocol before creating a checkpoint")

    version = next_safe_version(
        store, phase, next_checkpoint_version(state, phase))
    counts = (dict(state.phases[phase].counts)
              if phase in state.phases else {})
    clean_reason = (reason.strip() or "manual-full-store-freeze")[:160]
    record_checkpoint(
        state, phase,
        config={
            "reason": clean_reason,
            "kind": "full-store-freeze",
            "dashboard_included": bool(facts.get("dashboard")),
        },
        counts=counts, now=now, version=version,
        note="Complete current-store checkpoint created from the Web interface.",
    )
    snapshot_store(store, phase, version)
    save_state(state, store)
    return phase, version


@router.get("/store/{slug}/checkpoints")
def checkpoints_page(request: Request, slug: str, warning: str | None = None,
                     restored_phase: str | None = None,
                     created_phase: str | None = None,
                     created_version: int | None = None):
    store = _store_dir(request, slug)
    state = load_state(store)
    reconcile_checkpoint_catalog(store, state)
    checkpoints = sorted(state.checkpoints, key=lambda c: (c.phase, -c.version))
    context = {
        "slug": slug, "project_name": state.project_name, "active": "checkpoints",
        "checkpoints": checkpoints, "warning": warning,
        "restored_phase": restored_phase,
        "downstream_of_restored": DOWNSTREAM_CHAIN.get(restored_phase, []) if restored_phase else [],
        "created_phase": created_phase, "created_version": created_version,
    }
    context.update(_checkpoint_page_context(store, state))
    return request.app.state.templates.TemplateResponse(
        request, "checkpoints.html", context)


@router.post("/store/{slug}/checkpoints/create-full")
def checkpoints_create_full(request: Request, slug: str,
                            reason: str = Form("team-testing-handoff")):
    """Freeze the complete current store without rerunning any pipeline stage."""
    store = _store_dir(request, slug)
    try:
        phase, version = _create_full_checkpoint(store, reason)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return RedirectResponse(
        f"/store/{slug}/checkpoints?created_phase={phase}&created_version={version}",
        status_code=303,
    )


@router.post("/store/{slug}/checkpoints/create-dashboard")
def checkpoints_create_dashboard(request: Request, slug: str):
    """Snapshot the project after its synthesis, ready to export as a bundle
    a colleague can open with no model calls."""
    from urllib.parse import quote
    from living_evidence.tools.schema.steps import StepError, create_dashboard_checkpoint
    store = _store_dir(request, slug)
    try:
        version = create_dashboard_checkpoint(store)
    except StepError as exc:
        return RedirectResponse(f"/store/{slug}/checkpoints?warning={quote(str(exc))}",
                                status_code=303)
    return RedirectResponse(
        f"/store/{slug}/checkpoints?created_phase=dashboard&created_version={version}",
        status_code=303)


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
