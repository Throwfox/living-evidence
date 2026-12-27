"""Effect-measure families shown in the synthesis view, and inverting a ratio.

The comparison view shows hazard ratios, risk ratios, odds ratios and rate
ratios, each separately. Every other measure (risk differences, rates, counts)
is kept with its finding but belongs to the family "other".
"""
from __future__ import annotations

import math
from typing import Any

from living_evidence.tools.mismatch.effect_measures import is_unadjusted, resolve_effect_measure

__all__ = ["RATIO_FAMILIES", "invert_ratio", "is_subdistribution", "is_unadjusted", "measure_family",
           "ratio_interval"]

RATIO_FAMILIES = ("HR", "RR", "OR", "IRR")
# A subdistribution hazard ratio is shown with hazard ratios, and marked.
_FAMILY_BY_CODE = {"HR": "HR", "SHR": "HR", "RR": "RR", "OR": "OR", "IRR": "IRR"}


def measure_family(effect: str | None) -> str:
    """HR, RR, OR or IRR for a ratio the comparison view shows; else "other"."""
    spec = resolve_effect_measure(effect)
    return _FAMILY_BY_CODE.get(spec.code, "other") if spec else "other"


def is_subdistribution(effect: str | None) -> bool:
    spec = resolve_effect_measure(effect)
    return bool(spec and spec.code == "SHR")


def _positive(number: Any) -> float | None:
    if isinstance(number, bool) or not isinstance(number, (int, float)):
        return None
    number = float(number)
    return number if math.isfinite(number) and number > 0 else None


def ratio_interval(interval: Any) -> list[float] | None:
    """The interval as [low, high], or None when it is missing, incomplete or
    has a bound that is not a positive finite number."""
    if isinstance(interval, (list, tuple)) and len(interval) == 2:
        low, high = _positive(interval[0]), _positive(interval[1])
        if low is not None and high is not None:
            return sorted((low, high))
    return None


def invert_ratio(value: Any, interval: Any) -> tuple[float | None, list[float] | None]:
    """Express a ratio the other way round: A versus B becomes B versus A.

    The value becomes 1/value and the interval bounds are inverted and swapped.
    A value that is not a positive finite number cannot be a ratio and is not
    inverted: (None, None). An interval that is missing, incomplete or has a
    non-positive bound is dropped rather than guessed at.
    """
    point = _positive(value)
    if point is None:
        return None, None
    bounds = ratio_interval(interval)
    return 1 / point, ([1 / bounds[1], 1 / bounds[0]] if bounds else None)


def compares_studies(question: dict) -> bool:
    """Whether a question counts as having several studies: at least two of them give the
    same kind of ratio. HR, RR, OR and IRR are never compared with each other."""
    return max((question.get("by_family") or {}).values(), default=0) > 1
