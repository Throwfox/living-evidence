"""Classify raw claim flags into actionable review-workload dispositions.

``review_reasons`` remains the immutable audit trail produced by extraction,
verification, and normalization.  This module answers the operational question:
what work, if any, still has to happen for this claim?
"""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Iterable

from living_evidence.tools.schema.models import Claim


POLICY_VERSION = "claim-review-workload-v1"

NONE = "none"
HUMAN_REQUIRED = "human_required"
REMEDIATION_REQUIRED = "remediation_required"
NORMALIZATION_GOVERNANCE = "normalization_governance"
EXCLUDED_RESOLVED = "excluded_resolved"
INFORMATIONAL_RESOLVED = "informational_resolved"

DISPOSITIONS = (
    NONE,
    HUMAN_REQUIRED,
    REMEDIATION_REQUIRED,
    NORMALIZATION_GOVERNANCE,
    EXCLUDED_RESOLVED,
    INFORMATIONAL_RESOLVED,
)

_COLLISION = re.compile(r"claim identity collision:.*\((c_[0-9A-Za-z_-]+)\)")


def human_review_candidate_paths(store_dir: str | Path) -> list[Path]:
    """Return the immutable raw Claim inventory used for scientific review.

    Curation can exclude a Claim from the active synthesis layer while a human
    decision is still pending.  The review candidate layer therefore reads the
    complete raw inventory and keeps synthesis eligibility as a separate state.
    """
    return sorted((Path(store_dir) / "claims").glob("c_*.json"))


def decision_key_for_claim(claim: Claim) -> str:
    """Return the estimate-scoped review key, with legacy compatibility."""
    return (claim.review_keys or {}).get("estimate") or claim.content_key or claim.claim_id


def decision_for_claim(decisions: dict[str, dict], claim: Claim) -> dict | None:
    """Resolve a decision by estimate identity, then by the legacy content key."""
    return (decisions.get(decision_key_for_claim(claim))
            or decisions.get(claim.content_key or ""))


def _collision_key(claim: Claim) -> str | None:
    for reason in claim.review_reasons:
        match = _COLLISION.search(reason)
        if match:
            return match.group(1)
    return None


def unresolved_collision_claim_ids(claims: Iterable[Claim]) -> set[str]:
    """Return collision claims that the v2 estimate hierarchy cannot separate.

    A legacy claim-ID collision is resolved when every claim in its collision
    group has a non-empty, unique ``estimate_id`` under hierarchy schema v2.
    Raw collision reasons stay on the claims as audit provenance.
    """
    groups: dict[str, list[Claim]] = defaultdict(list)
    for claim in claims:
        key = _collision_key(claim)
        if key:
            groups[key].append(claim)

    unresolved: set[str] = set()
    for grouped in groups.values():
        estimate_ids = [claim.estimate_id for claim in grouped]
        resolved = (
            len(grouped) > 1
            and all(claim.hierarchy_schema_version >= 2 for claim in grouped)
            and all(estimate_ids)
            and len(set(estimate_ids)) == len(grouped)
        )
        if not resolved:
            unresolved.update(claim.claim_id for claim in grouped)
    return unresolved


def _human_decision_complete(claim: Claim, decision: dict | None) -> bool:
    if not decision or not decision.get("verdict"):
        return False
    return (claim.relevance.disposition != "uncertain" or
            decision.get("relevance_disposition") in {
                "protocol_specific", "out_of_scope"})


def load_recorded_decisions(store_dir: str | Path, slug: str) -> dict[str, dict]:
    path = Path(store_dir) / "reviews" / f"{slug}.json"
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return dict(payload.get("claims") or {})


def classify_claim_review(claim: Claim, *, unresolved_collision: bool = False,
                          recorded_decision: dict | None = None) -> dict:
    reasons = list(claim.review_reasons)
    status = claim.extraction_check.status if claim.extraction_check else None
    cause = claim.extraction_check.cause if claim.extraction_check else None
    relevance = claim.relevance.disposition
    content = claim.content_assessment.disposition
    normalization_reasons = [reason for reason in reasons if reason.startswith("normalize:")]
    has_collision = _collision_key(claim) is not None
    remediation = claim.remediation
    remediation_excluded = (
        remediation is not None and remediation.disposition.startswith("excluded_")
    )

    categories: list[str] = []
    if relevance == "out_of_scope":
        categories.append("relevance_exclusion")
    elif relevance == "uncertain":
        categories.append("relevance_adjudication")
    if status == "mismatch":
        categories.append("verification_mismatch")
    elif status in {"unsupported", "technical_failure"} or (
            claim.needs_review and status is None):
        categories.append("source_or_extraction_remediation")
    if content == "insufficient_content":
        categories.append("minimum_content_remediation")
    if normalization_reasons:
        categories.append("normalization_governance")
    if has_collision:
        categories.append(
            "identity_collision_unresolved" if unresolved_collision
            else "identity_collision_resolved_by_v2_hierarchy")
    if remediation is not None:
        categories.append(f"pipeline_remediation_{remediation.disposition}")
    decision_complete = _human_decision_complete(claim, recorded_decision)
    if decision_complete:
        categories.append("human_review_completed")

    raw_flagged = bool(claim.needs_review or reasons)
    if remediation_excluded:
        disposition = EXCLUDED_RESOLVED
    elif decision_complete:
        disposition = (EXCLUDED_RESOLVED
                       if ((recorded_decision or {}).get("relevance_disposition") == "out_of_scope"
                           or relevance == "out_of_scope")
                       else INFORMATIONAL_RESOLVED)
    elif relevance == "out_of_scope":
        disposition = EXCLUDED_RESOLVED
    elif relevance == "uncertain" or status == "mismatch" or unresolved_collision:
        disposition = HUMAN_REQUIRED
    elif status in {"unsupported", "technical_failure"} or (
            raw_flagged and status is None) or content == "insufficient_content":
        disposition = REMEDIATION_REQUIRED
    elif normalization_reasons:
        disposition = NORMALIZATION_GOVERNANCE
    elif raw_flagged:
        disposition = INFORMATIONAL_RESOLVED
    else:
        disposition = NONE

    return {
        "policy_version": POLICY_VERSION,
        "disposition": disposition,
        "human_review_required": disposition == HUMAN_REQUIRED,
        "raw_flagged": raw_flagged,
        "raw_reason_count": len(reasons),
        "categories": categories,
        "verification_status": status,
        "verification_cause": cause,
        "relevance_disposition": relevance,
        "content_disposition": content,
        "normalization_reason_count": len(normalization_reasons),
        "recorded_human_decision": decision_complete,
        "remediation_disposition": (
            remediation.disposition if remediation is not None else None),
    }


def classify_claims(claims: Iterable[Claim], *,
                    recorded_decisions: dict[str, dict] | None = None,
                    collision_reference_claims: Iterable[Claim] | None = None,
                    ) -> dict[int, dict]:
    """Classify every in-memory claim instance without collapsing legacy IDs.

    Historical stores can contain several distinct estimates with the same
    ``claim_id``. The object identity is therefore the lookup key for this
    run; callers use :func:`assessment_for_claim` with the same objects.
    """
    claim_list = list(claims)
    collision_inventory = (claim_list if collision_reference_claims is None
                           else list(collision_reference_claims))
    unresolved = unresolved_collision_claim_ids(collision_inventory)
    decisions = recorded_decisions or {}
    return {
        id(claim): classify_claim_review(
            claim,
            unresolved_collision=claim.claim_id in unresolved,
            recorded_decision=decision_for_claim(decisions, claim),
        )
        for claim in claim_list
    }


def assessment_for_claim(assessments: dict[int, dict], claim: Claim) -> dict:
    """Return the assessment for one claim from the same classified inventory."""
    return assessments[id(claim)]


def workload_counts(assessments: Iterable[dict], *, raw_only: bool = False) -> dict[str, int]:
    rows = (assessment for assessment in assessments
            if not raw_only or assessment["raw_flagged"])
    counts = Counter(assessment["disposition"] for assessment in rows)
    return {disposition: counts.get(disposition, 0) for disposition in DISPOSITIONS}
