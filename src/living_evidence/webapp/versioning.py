"""Checkpoint catalog and independently tracked active snapshot versions."""
from __future__ import annotations

from living_evidence.tools.state.ledger import ProjectState
from living_evidence.tools.state.resume import imported_checkpoint_context


_PHASE_ORDER = {
    "find": 1, "digest": 1, "judge": 1, "gate": 1,
    "extract": 2, "review": 2, "fidelity": 3, "normalize": 4,
    "canonicalize": 5, "aggregate": 5, "mismatch": 6, "dashboard": 7,
}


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
    imported = imported_checkpoint_context(state)
    source_phase = imported.get("source_phase") if imported else None
    source_rank = _PHASE_ORDER.get(source_phase or "", 0)
    from living_evidence.tools.demo import REPLAY_STAGES
    replay_alias = {"aggregate": "canonicalize", "review": "extract"}
    replay_stage = replay_alias.get(state.demo_replay_stage or "", state.demo_replay_stage)
    replay_rank = REPLAY_STAGES.index(replay_stage) if replay_stage in REPLAY_STAGES else -1
    for label, phase in rows:
        active = active_version(state, phase)
        included = bool(imported and source_rank and _PHASE_ORDER.get(phase, 99) <= source_rank)
        active_from_import = bool(
            imported and phase == source_phase and imported.get("imported_active")
            and active == imported.get("local_version"))
        replay_phase = replay_alias.get(phase, phase)
        replay_phase_rank = REPLAY_STAGES.index(replay_phase) if replay_phase in REPLAY_STAGES else 99
        replay_loaded = bool(
            state.demo_kind == "checkpoint_replay"
            and replay_rank >= 0
            and replay_phase_rank <= replay_rank
        )
        out.append({"label": label, "phase": phase,
                    "active": active, "options": phase_versions(state, phase),
                    "included_in_import": included,
                    "active_from_import": active_from_import,
                    "source_phase": source_phase if included else None,
                    "source_version": imported.get("source_version") if imported else None,
                    "replay_loaded": replay_loaded,
                    "replay_source_project": state.demo_replay_source_project,
                    "replay_source_checkpoint": state.demo_replay_source_checkpoint})
    return out
