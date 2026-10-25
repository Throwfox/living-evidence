"""Shared claim relevance, minimum-content, and synthesis-routing policy."""
from __future__ import annotations

from collections import Counter

from living_evidence.tools.schema.models import (
    Claim, ClaimContentAssessment, ClaimRelevance, Finding,
)

CONTENT_RULE_VERSION = "claim-content-v1"
RELEVANCE_PROMPT_VERSION = "claim-relevance-v1"
VERIFICATION_CAUSES = {
    "supported", "source_conflict", "model_error", "missing_supplement",
    "qualitative_evidence", "insufficient_claim_content", "source_not_found",
    "technical_failure", "unclassified",
}
_CAUSES_BY_STATUS = {
    "verified": {"supported", "qualitative_evidence"},
    "mismatch": {"source_conflict", "model_error"},
    "unsupported": {"model_error", "missing_supplement",
                    "insufficient_claim_content", "source_not_found"},
    "technical_failure": {"technical_failure"},
}


def coerce_claim_relevance(value, *, scope: str | None = None,
                           input_reference: dict | None = None,
                           backend: str | None = None,
                           model: str | None = None,
                           prompt_version: str | None = None) -> ClaimRelevance:
    raw = value if isinstance(value, dict) else {}
    disposition = raw.get("disposition")
    if disposition not in {"protocol_specific", "out_of_scope", "uncertain"}:
        disposition = "uncertain"
    reason = raw.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        reason = "extractor did not provide a usable claim-level relevance reason"
    return ClaimRelevance(
        disposition=disposition, reason=reason, judged_against=scope,
        method="extractor" if value is not None else "unjudged",
        backend=backend, model=model, prompt_version=prompt_version,
        input_reference=input_reference,
    )


def assess_claim_content_parts(*, population, intervention, outcome,
                               finding: Finding | None) -> ClaimContentAssessment:
    reasons: list[str] = []
    for name, facet in (("population", population), ("intervention", intervention),
                        ("outcome", outcome)):
        label = getattr(facet, "label", None)
        if not isinstance(label, str) or not label.strip() or label == "(unspecified)":
            reasons.append(f"missing {name}")
    if finding is None:
        reasons.append("missing finding")
        evidence_type = "incomplete"
    else:
        quote = (finding.quote or "").strip()
        if not quote:
            reasons.append("finding has no source quote")
        if finding.value is not None:
            evidence_type = "quantitative"
            if not (finding.effect or "").strip():
                reasons.append("quantitative finding has no effect measure")
        elif quote:
            evidence_type = "qualitative"
        else:
            evidence_type = "incomplete"
    complete = not reasons and evidence_type in {"quantitative", "qualitative"}
    return ClaimContentAssessment(
        evidence_type=evidence_type if complete else "incomplete",
        disposition="complete" if complete else "insufficient_content",
        reasons=reasons, rule_version=CONTENT_RULE_VERSION,
    )


def assess_claim_content(claim: Claim) -> ClaimContentAssessment:
    return assess_claim_content_parts(
        population=claim.population, intervention=claim.intervention,
        outcome=claim.outcome, finding=claim.finding,
    )


def default_verification_cause(status: str | None, evidence_type: str | None = None) -> str:
    if status == "verified":
        return "supported"
    if status == "mismatch":
        return "model_error"
    if status == "unsupported":
        return "source_not_found"
    if status == "technical_failure":
        return "technical_failure"
    return "unclassified"


def verification_cause_valid(status: str | None, cause: str | None) -> bool:
    return cause in _CAUSES_BY_STATUS.get(status or "", set())


def synthesis_route(claim: Claim, *, human_verdict: str | None = None) -> tuple[str | None, str]:
    """Return (quantitative|narrative|None, reason). Human approval is the
    validation reference for verification, but never overrides an explicit
    out-of-scope/uncertain relevance disposition."""
    if human_verdict == "reject":
        return None, "human_rejected"
    remediation = claim.remediation
    if remediation is not None and remediation.disposition.startswith("excluded_"):
        return None, f"remediation:{remediation.disposition}"
    if claim.relevance.disposition != "protocol_specific":
        return None, f"relevance:{claim.relevance.disposition}"
    content = assess_claim_content(claim)
    if content.disposition != "complete":
        return None, "content:insufficient_content"
    if any(not span.valid for span in claim.evidence):
        return None, "evidence:invalid_source_anchor"
    if not any(span.valid and span.field == "finding" for span in claim.evidence):
        return None, "evidence:missing_valid_finding"
    status = claim.extraction_check.status if claim.extraction_check else None
    if human_verdict != "approve" and status != "verified":
        return None, f"verification:{status or 'unverified'}"
    cause = (claim.extraction_check.cause if claim.extraction_check else None)
    cause = cause or default_verification_cause(status, content.evidence_type)
    accepted_causes = ({"supported", "qualitative_evidence"}
                       if content.evidence_type == "qualitative" else {"supported"})
    if human_verdict != "approve" and cause not in accepted_causes:
        return None, f"verification_cause:{cause}"
    if content.evidence_type == "qualitative":
        return "narrative", "eligible:narrative"
    return "quantitative", "eligible:quantitative"


def disposition_counts(claims: list[Claim]) -> dict:
    return {
        "relevance": dict(Counter(c.relevance.disposition for c in claims)),
        "content": dict(Counter(assess_claim_content(c).disposition for c in claims)),
        "evidence_type": dict(Counter(assess_claim_content(c).evidence_type for c in claims)),
        "verification_cause": dict(Counter(
            (c.extraction_check.cause if c.extraction_check and c.extraction_check.cause
             else default_verification_cause(
                 c.extraction_check.status if c.extraction_check else None,
                 assess_claim_content(c).evidence_type))
            for c in claims)),
    }
