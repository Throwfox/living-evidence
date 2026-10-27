"""Reconcile the run ledger with scientific artifacts already in a store.

Historical checkpoint stores can contain a complete downstream result while
their ledger still reflects a small, later repair run.  These helpers treat the
materialized artifacts as evidence of completed upstream work and can repair
the ledger without modifying any study, Claim, vocabulary, or synthesis file.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from living_evidence.tools.claims.curation import active_claim_paths
from living_evidence.tools.schema.mdio import read_node
from living_evidence.tools.state.ledger import (
    LineageEvent, PhaseState, PhaseStatus, ProjectState,
)


def _count_json(path: Path) -> int:
    return sum(1 for item in path.glob("*.json") if item.is_file())


def _load_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def materialized_facts(store_dir: str | Path) -> dict[str, object]:
    """Return artifact-backed workflow facts for one store."""
    store = Path(store_dir)
    claim_paths = active_claim_paths(store)
    question_count = _count_json(store / "canonical_question")
    completion = _load_json(store / "normalization-completion.json")
    technical = completion.get("technical_completion") or {}
    readiness = completion.get("synthesis_readiness") or {}
    return {
        "studies": _count_json(store / "studies"),
        "claims": len(claim_paths),
        "claim_paths": claim_paths,
        "normalization_completion": completion,
        "normalization_technical_complete": bool(technical.get("passed")),
        "normalization_gate_passed": bool(readiness.get("passed")),
        "normalization_not_ready": int(readiness.get("not_ready_claims") or 0),
        "questions": question_count,
        "mismatch": (store / "mismatch" / "map.json").is_file(),
        "fidelity": (store / "fidelity" / "map.json").is_file(),
        "dashboard": (store / "dashboard.html").is_file(),
    }


def materialized_done(facts: dict[str, object], phase: str) -> bool:
    """Whether persisted artifacts prove that a phase produced usable output."""
    claims = int(facts.get("claims") or 0)
    questions = int(facts.get("questions") or 0)
    downstream = bool(questions or facts.get("mismatch") or facts.get("fidelity")
                      or facts.get("dashboard"))
    if phase in {"find", "digest", "judge", "gate", "extract"}:
        return bool(claims or downstream)
    if phase == "normalize":
        return bool(facts.get("normalization_technical_complete") or downstream)
    if phase == "aggregate":
        return bool(questions or facts.get("mismatch") or facts.get("dashboard"))
    if phase == "mismatch":
        return bool(facts.get("mismatch") or facts.get("dashboard"))
    if phase == "fidelity":
        return bool(facts.get("fidelity"))
    return False


def effective_phase(state: ProjectState, store_dir: str | Path, phase: str,
                    facts: dict[str, object] | None = None) -> PhaseState:
    """Return a display phase that also respects materialized results."""
    recorded = state.phases.get(phase) or PhaseState(
        status=PhaseStatus.blocked if phase == "extract" else PhaseStatus.pending)
    if recorded.status == PhaseStatus.done or state.protocol_changed_at:
        return recorded
    facts = facts or materialized_facts(store_dir)
    if materialized_done(facts, phase):
        return recorded.model_copy(update={"status": PhaseStatus.done})
    return recorded


def _normalization_counts(facts: dict[str, object]) -> dict[str, object]:
    claims_coded = 0
    fields_coded = 0
    fields_attempted = 0
    proposal_ids: set[str] = set()
    for path in facts.get("claim_paths") or []:
        try:
            claim = read_node(path)
        except (OSError, ValueError):
            continue
        coded_this_claim = 0
        for name in ("population", "intervention", "comparator", "outcome"):
            facet = getattr(claim, name, None)
            if facet is not None and getattr(facet, "label", None):
                fields_attempted += 1
            if facet is not None and getattr(facet, "code", None):
                fields_coded += 1
                coded_this_claim += 1
        if coded_this_claim:
            claims_coded += 1
        proposal_ids.update(str(item) for item in (claim.proposal_refs or []) if item)
    return {
        "claims_coded": claims_coded,
        "fields_coded": fields_coded,
        "fields_attempted": fields_attempted,
        "matched": fields_coded,
        "proposed_new": len(proposal_ids),
        "missing": max(0, fields_attempted - fields_coded),
        "needs_review": int(facts.get("normalization_not_ready") or 0),
        "technical_complete": bool(facts.get("normalization_technical_complete")),
        "completion_gate_passed": bool(facts.get("normalization_gate_passed")),
    }


def reconcile_materialized_state(store_dir: str | Path, state: ProjectState,
                                 *, now: str | None = None) -> dict[str, object]:
    """Repair stale phase metadata from store artifacts and return a receipt.

    The caller decides when to persist ``state``.  Scientific artifacts remain
    untouched and every mutation is summarized in a lineage event.
    """
    store = Path(store_dir)
    facts = materialized_facts(store)
    if state.protocol_changed_at:
        return {"changed": [], "facts": facts,
                "reason": "protocol changed; retained recorded invalidation state"}
    changed: list[str] = []
    stamp = now or datetime.now(timezone.utc).isoformat()

    claim_studies: set[str] = set()
    for path in facts.get("claim_paths") or []:
        try:
            claim_studies.add(read_node(path).study_id)
        except (OSError, ValueError):
            continue
    studies = int(facts.get("studies") or 0)
    claims = int(facts.get("claims") or 0)

    derived_counts: dict[str, dict[str, object]] = {
        "find": {"studies": studies},
        "digest": {"records": studies},
        "judge": {"screened": studies},
        "gate": {"accepted": studies},
        "extract": {
            "studies_extracted": len(claim_studies),
            "studies_with_claims": len(claim_studies),
            "claims": claims,
            "needs_fulltext": max(0, studies - len(claim_studies)),
        },
        "normalize": _normalization_counts(facts),
        "aggregate": {"questions": int(facts.get("questions") or 0)},
    }
    for name in ("find", "digest", "judge", "gate", "extract", "normalize",
                 "aggregate", "mismatch", "fidelity"):
        if not materialized_done(facts, name):
            continue
        phase = state.phases.get(name) or PhaseState()
        updates = derived_counts.get(name)
        if phase.status != PhaseStatus.done or (updates and phase.counts != updates):
            state.phases[name] = PhaseState(
                status=PhaseStatus.done,
                counts=updates if updates is not None else dict(phase.counts),
                last_run=phase.last_run or stamp,
            )
            changed.append(name)

    if facts.get("dashboard") and state.protocol:
        if state.dashboard_protocol_version != state.protocol.version:
            state.dashboard_protocol_version = state.protocol.version
            changed.append("dashboard")

    if changed:
        state.updated = stamp
        detail = json.dumps({
            "phases": changed,
            "studies": studies,
            "claims": claims,
            "questions": int(facts.get("questions") or 0),
            "reason": "reconciled ledger with materialized store artifacts",
        }, sort_keys=True)
        state.lineage.append(LineageEvent(
            date=stamp, kind="materialized-state-reconciliation", detail=detail))
    return {"changed": changed, "facts": facts}
