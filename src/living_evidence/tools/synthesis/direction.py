"""Which way round a reported ratio is.

A claim lists two arms, an intervention and a comparator, but that order does
not say which group the ratio is relative to: some findings list the arms one
way and report the ratio the other. Direction is therefore read from wording,
never from arm order.

This module holds the deterministic half of that reading: matching a stated
comparison such as "GLP-1RA vs DPP-4i" to a claim's two arms. It answers only
when the statement is unambiguous, and otherwise returns None.
"""
from __future__ import annotations

import re

# "A vs B": the ratio is A relative to B.
_SEPARATOR = re.compile(
    r"\s+(?:vs\.?|versus|compared\s+(?:with|to)|relative\s+to|against)\s+", re.IGNORECASE)
_TOKEN = re.compile(r"[a-z]+|\d+")
_NEGATION = {"non", "no", "not", "never", "without", "unexposed", "nonuser", "nonusers",
             "nonuse", "control", "controls", "placebo"}
# Words that describe taking a drug rather than which drug it is.
_FILLER = {"use", "user", "users", "using", "used", "initiator", "initiators", "initiation",
           "new", "group", "arm", "cohort", "treated", "treatment", "therapy", "exposure",
           "exposed", "patients", "the", "of", "with", "a", "an", "and", "or", "in", "on"}


def _tokens(text: str) -> set[str]:
    return set(_TOKEN.findall(text.lower().replace("_", " ")))


def _is_negated(tokens: set[str]) -> bool:
    return bool(tokens & _NEGATION)


def _fit(side: set[str], arm: set[str]) -> float:
    """How well one side of a stated comparison names one arm: the share of the
    side's meaningful words found in the arm's label. A side that says "non-users"
    never fits an arm that is not a non-use arm, and the other way round, even
    though a non-use arm's label names the drug as well."""
    if _is_negated(side) != _is_negated(arm):
        return 0.0
    words = side - _FILLER - _NEGATION
    if not words:
        # A side such as "control" or "non-users" fits any arm of the same kind.
        return 1.0 if _is_negated(side) else 0.0
    return len(words & arm) / len(words)


def stated_orientation(stated: str | None, intervention: str | None,
                       comparator: str | None) -> str | None:
    """Read a stated comparison against a claim's arms.

    Returns "as_listed" when the statement is the claim's intervention relative
    to its comparator, "reversed" when it is the other way round, and None when
    there is no statement, it is not a comparison of two groups, or it does not
    clearly name the two arms.
    """
    if not stated or not intervention or not comparator:
        return None
    parts = _SEPARATOR.split(stated.strip())
    if len(parts) != 2:
        return None
    first, second = _tokens(parts[0]), _tokens(parts[1])
    arm_i, arm_c = _tokens(intervention), _tokens(comparator)
    first_i, first_c = _fit(first, arm_i), _fit(first, arm_c)
    second_i, second_c = _fit(second, arm_i), _fit(second, arm_c)
    if first_i > first_c and second_c > second_i:
        return "as_listed"
    if first_c > first_i and second_i > second_c:
        return "reversed"
    return None


def wording_orientation(stated: str | None,
                        label: str | None) -> tuple[str | None, bool]:
    """Combine the two readings of a finding's wording: the stated comparison
    matched to the arms (`stated`: as_listed, reversed or None) and the label
    pass's reading of the fields and quote (`label`: as_listed, reversed,
    unclear or None).

    Returns (orientation, conflict). When both readings answer and they differ,
    there is no orientation and `conflict` is True: the direction is unknown and
    no fallback applies. When only one answers, it is used.
    """
    label = label if label in ("as_listed", "reversed") else None
    if stated and label and stated != label:
        return None, True
    return stated or label, False
