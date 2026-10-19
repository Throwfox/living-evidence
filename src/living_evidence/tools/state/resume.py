"""Continuation guidance recorded by historical checkpoint imports."""
from __future__ import annotations

import json


_STAGE_PHASE = {
    "find": "find",
    "extract": "extract",
    "normalize": "normalize",
    "canonicalize": "aggregate",
    "aggregate": "aggregate",
    "mismatch": "mismatch",
    "fidelity": "fidelity",
    "dashboard": None,
}

_STAGE_ACTION = {
    "find": "Continue the imported project with `find`.",
    "extract": "Continue the imported project with `extract`.",
    "normalize": "Continue the imported project with `normalize` and complete its gate.",
    "canonicalize": "Continue the imported project with `canonicalize`.",
    "aggregate": "Continue the imported project with `canonicalize`.",
    "mismatch": "Continue the imported project with `mismatch`.",
    "fidelity": "Continue the imported project with `fidelity`.",
    "dashboard": "Continue the imported project with `dashboard`.",
}


def imported_resume_stage(state) -> str | None:
    """Return an unfinished continuation stage recorded by the latest import."""
    for event in reversed(state.lineage):
        if event.kind not in {"checkpoint-import", "checkpoint-bundle-import"}:
            continue
        try:
            detail = json.loads(event.detail)
        except (TypeError, json.JSONDecodeError):
            return None
        stage = detail.get("next_stage")
        if stage not in _STAGE_PHASE:
            return None
        phase = _STAGE_PHASE[stage]
        if phase is None:
            return stage
        phase_state = state.phases.get(phase)
        if phase_state is None or phase_state.status.value != "done":
            return stage
        return None
    return None


def imported_resume_action(state) -> str | None:
    stage = imported_resume_stage(state)
    return _STAGE_ACTION.get(stage) if stage else None
