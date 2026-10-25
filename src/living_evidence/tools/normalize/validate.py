"""Validate-only coding of already-controlled claim fields (normalization Tier 2).

These fields carry a canonical token straight from extraction (no LLM mapping
needed): the pass just checks membership in a fixed vocab and returns review
reasons for any out-of-vocab value, so a novel/garbled token surfaces for human
review instead of silently fragmenting the canonical layer. estimand enums
(intercurrent_event_strategy, causal_contrast) are already validated at claim
build time (extract/claims.py::_estimand_enum_reasons) and are NOT re-checked here.
"""
from __future__ import annotations

# Effect-measure tokens (lowercased). Generous canonical set so legitimate
# measures never flag; genuinely odd values do.
_EFFECT_VOCAB = {
    "hr", "ahr", "or", "aor", "rr", "arr", "irr", "shr", "sir", "smr",
    "rd", "md", "smd", "wmd", "beta", "b", "coefficient", "change",
    "hazard ratio", "odds ratio", "risk ratio", "rate ratio",
    "incidence rate ratio", "subdistribution hazard ratio",
    "risk difference", "mean difference",
    "incidence rate", "proportion", "absolute risk", "mean change",
    "event count", "number needed to harm", "nnh",
}
_COMPARATOR_TYPE_VOCAB = {"active_comparator", "non_user", "other"}
_OUTCOME_LEVEL_VOCAB = {"clinical", "surrogate"}


def _check(value, vocab, field_name) -> list[str]:
    if value is None:
        return []
    v = str(value).strip().lower()
    if not v:
        return []
    if v not in vocab:
        return [f"non-canonical {field_name}: {value}"]
    return []


def validate_controlled_fields(claim) -> list[str]:
    """Return review reasons for any out-of-vocab controlled-field value on the
    claim (Finding.effect, RWE.comparator_type, outcome.level). Empty list = all
    controlled values are canonical (or absent)."""
    reasons: list[str] = []
    if claim.finding is not None:
        reasons += _check(claim.finding.effect, _EFFECT_VOCAB, "Finding.effect")
    if claim.rwe is not None:
        reasons += _check(claim.rwe.comparator_type, _COMPARATOR_TYPE_VOCAB,
                          "RWE.comparator_type")
    if claim.outcome is not None:
        reasons += _check(claim.outcome.level, _OUTCOME_LEVEL_VOCAB, "outcome.level")
    return reasons
