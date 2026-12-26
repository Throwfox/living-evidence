"""Continuation guidance recorded by historical checkpoint imports."""
from __future__ import annotations

import json

from living_evidence.tools.normalize.resilience import split_completion_gate_reasons


_STAGE_PHASE = {
    "find": "find",
    "extract": "extract",
    "normalize": "normalize",
    "normalize_review": "normalize",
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
    "normalize_review": "Review the imported normalization results and resolve its completion gate.",
    "canonicalize": "Continue the imported project with `canonicalize`.",
    "aggregate": "Continue the imported project with `canonicalize`.",
    "mismatch": "Continue the imported project with `mismatch`.",
    "fidelity": "Continue the imported project with `abstract-check`.",
    "dashboard": "Continue the imported project with `dashboard`.",
    "refresh": "The imported project is complete; open its dashboard, or run `refresh` for new papers.",
}


def imported_checkpoint_context(state) -> dict | None:
    """Return presentation metadata for the latest historical checkpoint import.

    Imported stores intentionally contain one locally registered checkpoint.  The
    source phase/version and continuation decision remain in lineage so the UI can
    distinguish imported artifacts from stages executed in the current store.
    """
    detail = None
    for event in reversed(state.lineage):
        if event.kind not in {"checkpoint-import", "checkpoint-bundle-import"}:
            continue
        try:
            candidate = json.loads(event.detail)
        except (TypeError, json.JSONDecodeError):
            return None
        if isinstance(candidate, dict):
            detail = candidate
        break
    if detail is None:
        return None

    source_phase = detail.get("source_phase")
    phase_matches = [c for c in state.checkpoints if not source_phase or c.phase == source_phase]
    imported_matches = [c for c in phase_matches if c.config.get("reason") in {
        "checkpoint-bundle-import", "historical-checkpoint-import",
    }]
    imported_checkpoint = (max(imported_matches, key=lambda c: (c.timestamp, c.version))
                           if imported_matches else None)
    active_version = state.active_checkpoints.get(source_phase) if source_phase else None
    active_checkpoint = next(
        (c for c in phase_matches if c.version == active_version), None)
    current_checkpoint = active_checkpoint or imported_checkpoint
    if current_checkpoint is None and phase_matches:
        current_checkpoint = max(phase_matches, key=lambda c: (c.timestamp, c.version))
    if imported_checkpoint is None:
        imported_checkpoint = current_checkpoint
    counts = dict(current_checkpoint.counts) if current_checkpoint else {}
    gate_reasons = list(counts.get("completion_gate_reasons") or [])
    blocking_gate_reasons, vocabulary_advisories = split_completion_gate_reasons(
        gate_reasons)
    effective_gate_passed = bool(counts.get("completion_gate_passed")) or bool(
        gate_reasons and not blocking_gate_reasons)
    return {
        "source_phase": source_phase,
        "source_version": detail.get("source_version"),
        "next_stage": detail.get("next_stage"),
        "downstream_ready": detail.get("downstream_ready"),
        "local_version": imported_checkpoint.version if imported_checkpoint else None,
        "active_version": current_checkpoint.version if current_checkpoint else None,
        "imported_active": bool(
            imported_checkpoint and current_checkpoint
            and imported_checkpoint.version == current_checkpoint.version),
        "counts": counts,
        "technical_complete": bool(counts.get("technical_complete")),
        "completion_gate_passed": effective_gate_passed,
        "completion_gate_reasons": blocking_gate_reasons,
        "vocabulary_advisories": vocabulary_advisories,
    }


def imported_resume_stage(state) -> str | None:
    """Return an unfinished continuation stage recorded by the latest import."""
    context = imported_checkpoint_context(state)
    if context is None:
        return None
    stage = context.get("next_stage")
    if stage not in _STAGE_PHASE:
        return None
    if (stage == "normalize" and context["technical_complete"]
            and not context["completion_gate_passed"]):
        return "normalize_review"
    if (stage == "normalize" and context["technical_complete"]
            and context["completion_gate_passed"]):
        stage = "canonicalize"
    phase = _STAGE_PHASE[stage]
    if phase is None:
        return stage
    phase_state = state.phases.get(phase)
    if phase_state is None or phase_state.status.value != "done":
        return stage
    return None


def imported_resume_action(state) -> str | None:
    stage = imported_resume_stage(state)
    return _STAGE_ACTION.get(stage) if stage else None
