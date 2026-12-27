"""Controlled effect-measure semantics for evidence comparison.

Each supported measure defines its null value, scale, and numeric orientation.
Unknown and raw measures remain indeterminate until an explicit rule is added.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class EffectMeasureSpec:
    code: str
    scale: str
    null_value: float
    orientation: int = 1


_SPECS = {
    "HR": EffectMeasureSpec("HR", "ratio", 1.0),
    "RR": EffectMeasureSpec("RR", "ratio", 1.0),
    "OR": EffectMeasureSpec("OR", "ratio", 1.0),
    "IRR": EffectMeasureSpec("IRR", "ratio", 1.0),
    "SHR": EffectMeasureSpec("SHR", "ratio", 1.0),
    "PR": EffectMeasureSpec("PR", "ratio", 1.0),
    "RD": EffectMeasureSpec("RD", "difference", 0.0),
    "RATE_DIFFERENCE": EffectMeasureSpec("RATE_DIFFERENCE", "difference", 0.0),
    "MD": EffectMeasureSpec("MD", "difference", 0.0),
    "SMD": EffectMeasureSpec("SMD", "difference", 0.0),
    "BETA": EffectMeasureSpec("BETA", "difference", 0.0),
    "CORRELATION": EffectMeasureSpec("CORRELATION", "correlation", 0.0),
    # Positive absolute risk reduction represents a reduction in the outcome.
    "ARR": EffectMeasureSpec("ARR", "difference", 0.0, orientation=-1),
}

_ALIASES = {
    "hr": "HR", "hazard ratio": "HR", "adjusted hazard ratio": "HR",
    "adjusted hr": "HR", "ahr": "HR",
    "rr": "RR", "risk ratio": "RR", "relative risk": "RR", "adjusted risk ratio": "RR",
    "adjusted rr": "RR", "adjusted relative risk": "RR",
    "or": "OR", "odds ratio": "OR", "adjusted odds ratio": "OR",
    "adjusted or": "OR", "aor": "OR",
    "irr": "IRR", "incidence rate ratio": "IRR", "rate ratio": "IRR",
    "airr": "IRR", "adjusted irr": "IRR", "adjusted rate ratio": "IRR",
    "adjusted incidence rate ratio": "IRR",
    "shr": "SHR", "sdhr": "SHR", "subdistribution hazard ratio": "SHR",
    "uhr": "HR", "urr": "RR", "uor": "OR", "uirr": "IRR", "ushr": "SHR",
    "pr": "PR", "prevalence ratio": "PR",
    "rd": "RD", "risk difference": "RD", "absolute risk difference": "RD",
    "rate difference": "RATE_DIFFERENCE", "incidence rate difference": "RATE_DIFFERENCE",
    "md": "MD", "mean difference": "MD", "difference in means": "MD",
    "smd": "SMD", "standardized mean difference": "SMD", "standardised mean difference": "SMD",
    "beta": "BETA", "regression coefficient": "BETA", "coefficient": "BETA",
    "correlation": "CORRELATION", "correlation coefficient": "CORRELATION",
    # "arr" alone is not listed: its meaning depends on its capitals, which
    # _arr_by_capitals reads before case is folded.
    "absolute risk reduction": "ARR",
}


# Words that say which model a ratio comes from, not what it measures: "Crude HR",
# "Multivariable-adjusted OR", "IPTW-weighted HR".
_MODEL_WORDS = re.compile(
    r"^(?:(?:crude|unadjusted|univaria(?:ble|te)|multivaria(?:ble|te)|(?:fully |partially |partly )?adjusted|"
    r"(?:iptw |iptw|ipw |sipt?w )?weighted)\s+)+")
_UNADJUSTED = re.compile(r"\b(?:crude|unadjusted|univaria(?:ble|te)|uhr|urr|uor|uirr|ushr)\b")
# A table's footnote mark read as part of the name: "aHR4".
_FOOTNOTE = re.compile(r"^(a?(?:hr|rr|or|irr|shr))\d$")


def _normalize_name(value: str | None) -> str:
    text = str(value or "").strip().casefold()
    text = re.sub(r"[\-_]+", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text


def _arr_by_capitals(effect: str | None) -> str | None:
    """Tell the two measures abbreviated "ARR" apart, or return "" if the label
    is neither. Returns "RR", "ARR", or None when it cannot be told.

    "aRR" is an adjusted relative risk: a ratio whose null is 1. "ARR" is an
    absolute risk reduction: a difference whose null is 0 and where a positive
    value means fewer events. Reading the first as the second turned every
    harmful adjusted relative risk into a decrease. Only the capitals separate
    them, so a spelling such as "arr" is left undetermined rather than guessed.
    """
    leading = re.split(r"\s*[\[(]", str(effect or "").strip(), maxsplit=1)[0]
    token = re.sub(r"[\s\-_]+", "", leading)
    if token.casefold() != "arr":
        return ""
    if token == "aRR":
        return "RR"
    if token == "ARR":
        return "ARR"
    return None


def resolve_effect_measure(effect: str | None) -> EffectMeasureSpec | None:
    """Resolve a stored effect label to an explicit supported specification."""
    normalized = _normalize_name(effect)
    if not normalized:
        return None
    by_capitals = _arr_by_capitals(effect)
    if by_capitals != "":
        return _SPECS.get(by_capitals) if by_capitals else None
    code = _ALIASES.get(normalized)
    if code is None:
        # Accept common labels with a parenthetical qualifier, such as
        # "HR (adjusted)", only when the leading token is itself controlled.
        leading = re.split(r"\s*[\[(,]", normalized, maxsplit=1)[0].strip()
        code = _ALIASES.get(leading)
    if code is None:
        bare = _ALIASES.get(_FOOTNOTE.sub(r"\1", _MODEL_WORDS.sub("", leading)))
        code = bare if bare and _SPECS[bare].scale == "ratio" else None
    return _SPECS.get(code) if code else None


def is_unadjusted(effect: str | None) -> bool:
    """True for a ratio whose own name says it is unadjusted: "Crude HR", "uOR"."""
    spec = resolve_effect_measure(effect)
    return bool(spec and spec.scale == "ratio" and _UNADJUSTED.search(_normalize_name(effect)))


def assess_effect_direction(effect: str | None, value: Any, ci: Any) -> dict[str, Any]:
    """Classify direction using controlled null and uncertainty semantics."""
    spec = resolve_effect_measure(effect)
    if spec is None:
        return {
            "measure": None, "scale": None, "null_value": None,
            "orientation": None, "direction": "unknown",
            "reason": "unsupported_or_missing_effect_measure",
        }

    def _number(item):
        return (float(item) if isinstance(item, (int, float))
                and math.isfinite(float(item)) else None)

    point = _number(value)
    interval = None
    if isinstance(ci, (list, tuple)) and len(ci) == 2:
        lo, hi = _number(ci[0]), _number(ci[1])
        if lo is not None and hi is not None:
            interval = tuple(sorted((lo, hi)))

    def _orient(direction: str) -> str:
        if spec.orientation == 1:
            return direction
        return "decrease" if direction == "increase" else "increase"

    if interval is not None:
        lo, hi = interval
        if hi < spec.null_value:
            direction = _orient("decrease")
            reason = "confidence_interval_below_null"
        elif lo > spec.null_value:
            direction = _orient("increase")
            reason = "confidence_interval_above_null"
        else:
            direction = "uncertain"
            reason = "confidence_interval_includes_null"
    elif point is not None:
        if point < spec.null_value:
            direction = _orient("decrease")
            reason = "point_estimate_below_null"
        elif point > spec.null_value:
            direction = _orient("increase")
            reason = "point_estimate_above_null"
        else:
            direction = "none"
            reason = "point_estimate_at_null"
    else:
        direction = "unknown"
        reason = "missing_numeric_estimate"

    return {
        "measure": spec.code,
        "scale": spec.scale,
        "null_value": spec.null_value,
        "orientation": "standard" if spec.orientation == 1 else "reversed",
        "direction": direction,
        "reason": reason,
    }
