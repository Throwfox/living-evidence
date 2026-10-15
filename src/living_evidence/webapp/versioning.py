"""Checkpoint catalog and independently tracked active snapshot versions."""
from __future__ import annotations

from living_evidence.tools.state.ledger import ProjectState


def active_version(state: ProjectState, phase: str) -> int | None:
    if phase in state.active_checkpoints:
        return state.active_checkpoints[phase] or None
    versions = [c.version for c in state.checkpoints if c.phase == phase]
    return max(versions) if versions else None


def phase_versions(state: ProjectState, phase: str) -> list[int]:
    return sorted({c.version for c in state.checkpoints if c.phase == phase})


def version_rows(state: ProjectState, rows: list[tuple[str, str]]) -> list[dict]:
    """`rows` is a list of (label, phase_key) pairs, e.g.
    [("Normalize (this stage)", "normalize"), ("Extract (upstream)", "extract")]."""
    out = []
    for label, phase in rows:
        out.append({"label": label, "phase": phase,
                    "active": active_version(state, phase), "options": phase_versions(state, phase)})
    return out
