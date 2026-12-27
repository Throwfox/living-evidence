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
from dataclasses import dataclass
from typing import Any

from living_evidence.tools.synthesis.measures import invert_ratio, ratio_interval

# "A vs B": the ratio is A relative to B.
_SEPARATOR = re.compile(
    r"\s+(?:vs\.?|versus|compared\s+(?:with|to)|relative\s+to|against)\s+", re.IGNORECASE)
_TOKEN = re.compile(r"[a-z]+|\d+")
# Spellings of one drug class (or procedure) written several ways, brought to one
# form before the words are compared: "DPP-4i", "DPP4 inhibitors" and "dipeptidyl
# peptidase-4 inhibitor" all become "dpp4".
_ALIASES = tuple((re.compile(pattern), replacement) for pattern, replacement in (
    (r"glucagon[\s-]*like\s+peptide[\s-]*1(?:\s+receptor)?(?:\s+agonists?|\s+analogues?|\s+analogs?)?",
     " glp1 "),
    (r"\bglp[\s_-]*1[\s_-]*(?:ras?|receptor\s+agonists?|agonists?|analogues?|analogs?)?(?![a-z])",
     " glp1 "),
    (r"dipeptidyl[\s-]*peptidase[\s-]*(?:4|iv)(?:\s+inhibitors?)?", " dpp4 "),
    (r"\bdpp[\s_-]*(?:4|iv)[\s_-]*(?:is|i|inhibitors?)?(?![a-z])", " dpp4 "),
    (r"sodium[\s-]*glucose\s+co-?transporter[\s-]*2(?:\s+inhibitors?)?", " sglt2 "),
    (r"\bsglt[\s_-]*2[\s_-]*(?:is|i|inhibitors?)?(?![a-z])", " sglt2 "),
    (r"\bsulph?onylureas?\b|\bsus?\b", " sulfonylurea "),
    (r"\bthiazolidinediones?\b|\btzds?\b|\bglitazones?\b", " thiazolidinedione "),
    (r"\b(?:bms|mbs)\b|\bbariatric\s+(?:and\s+)?metabolic\s+surgery\b"
     r"|\bmetabolic\s+(?:and\s+)?bariatric\s+surgery\b", " bariatric surgery "),
))


_BRACKETS = re.compile(r"\([^()]*\)")


def _drop_restated_comparisons(label: str) -> str:
    """Bracketed text in an arm label that restates the comparison ("ever-use vs
    never-use") describes the contrast, not the arm, so it is left out."""
    def keep(match: re.Match) -> str:
        restates = _SEPARATOR.search(f" {match.group(0)[1:-1]} ")
        return " " if restates else match.group(0)
    return _BRACKETS.sub(keep, label)


def _singular(word: str) -> str:
    """'insulins' and 'insulin' compare equal; short words are left alone."""
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


_NEGATION = {_singular(w) for w in (
    "non", "no", "not", "never", "without", "unexposed", "nonexposed", "untreated", "neither",
    "nor", "nonuser", "nonusers", "nonuse", "control", "controls", "placebo")}
# Words that describe taking a drug rather than which drug it is.
_FILLER = {_singular(w) for w in (
    "use", "user", "users", "using", "used", "initiator", "initiators", "initiation",
    "new", "ever", "current", "only", "alone", "group", "arm", "cohort", "treated",
    "treatment", "therapy", "exposure", "exposed", "patients", "the", "of", "with", "a", "an",
    "and", "or", "in", "on")}
# A side that says only this refers to the claim's comparator arm, whatever it is.
_REFERENCE = {"comparator", "reference", "referent"}


def _tokens(text: str) -> set[str]:
    text = text.lower().replace("_", " ")
    for pattern, replacement in _ALIASES:
        text = pattern.sub(replacement, text)
    return {_singular(word) for word in _TOKEN.findall(text)}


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
        # A side such as "control" or "non-users" fits any arm that takes no drug, and
        # one such as "users" or "exposed" any arm that does: when the two arms differ
        # that way it names one of them, and when they do not the two fits tie.
        return 1.0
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
    # A remark in brackets ("HR < 1 favours surgery") is not part of the comparison.
    parts = _SEPARATOR.split(_BRACKETS.sub(" ", stated).strip())
    if len(parts) != 2:
        return None
    first, second = _tokens(parts[0]), _tokens(parts[1])
    arm_i = _tokens(_drop_restated_comparisons(intervention))
    arm_c = _tokens(_drop_restated_comparisons(comparator))

    def fits(side: set[str]) -> tuple[float, float]:
        words = side - _FILLER - _NEGATION
        if words and words <= _REFERENCE:
            return 0.0, 1.0                   # "vs comparator" names the comparator arm
        return _fit(side, arm_i), _fit(side, arm_c)

    (first_i, first_c), (second_i, second_c) = fits(first), fits(second)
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


@dataclass(frozen=True)
class DirectionInput:
    stated: str | None                    # stated_orientation(): as_listed, reversed or None
    label: str | None                     # the label pass's orientation
    states_comparison: bool               # the finding carries a stated comparison at all
    has_comparator: bool
    intervention_is_index: bool           # the claim's intervention arm is the index drug
    comparator_is_index: bool
    study_single_comparison: bool         # the study compares exactly one pair of groups
    # The study's reference group, placed on this claim's arms: True when it is
    # the claim's comparator, False when it is its intervention, None if unknown.
    study_reference_is_comparator: bool | None
    # The same, from the study's other findings on this very comparison whose own
    # wording is clear: None unless they all have the same reference group.
    others_reference_is_comparator: bool | None = None


@dataclass(frozen=True)
class Direction:
    orientation: str | None    # as_listed | reversed | None
    source: str                # wording | from_study_design | from_other_findings | unknown
    reason: str | None         # why it is unknown
    invert: bool | None        # turn the ratio round to show index versus comparator;
                               # None when unknown, or when there is no single index arm


def decide_direction(given: DirectionInput) -> Direction:
    """Decide which way round a ratio is, in this order: the finding's own
    wording; failing that, for a finding that states no comparison in a study
    with a single comparison, the study's reference group ("from study design");
    failing that, the reference group of the study's other findings on the same
    comparison ("from other findings"); otherwise unknown. This is about which arm
    the ratio is relative to, never about whether the effect goes up or down.
    Readings that disagree are never overridden."""
    if not given.has_comparator:
        return Direction(None, "unknown", "no_comparator", None)
    orientation, conflict = wording_orientation(given.stated, given.label)
    if conflict:
        return Direction(None, "unknown", "conflict", None)
    source = "wording"
    if orientation is None:
        if given.states_comparison:
            return Direction(None, "unknown", "stated_comparison_unread", None)
        if given.study_single_comparison and given.study_reference_is_comparator is not None:
            reference, source = given.study_reference_is_comparator, "from_study_design"
        elif given.others_reference_is_comparator is not None:
            reference, source = given.others_reference_is_comparator, "from_other_findings"
        else:
            return Direction(None, "unknown", "not_stated" if given.study_single_comparison
                             else "several_comparisons", None)
        orientation = "as_listed" if reference else "reversed"
    if given.intervention_is_index == given.comparator_is_index:
        # Both arms, or neither, are the index drug: nothing to turn round.
        return Direction(orientation, source, None, None)
    return Direction(orientation, source, None,
                     (orientation == "reversed") != given.comparator_is_index)


def express_as_index(value: Any, interval: Any,
                     invert: bool) -> tuple[float | None, list[float] | None, str | None]:
    """The estimate as index versus comparator: (value, interval, problem).

    A value that is not a positive finite number cannot be a ratio: it is
    flagged "not_a_ratio" and never inverted. An interval that is missing,
    incomplete or has a non-positive bound is dropped, not guessed at.
    """
    turned, turned_interval = invert_ratio(value, interval)
    if turned is None:
        return None, None, "not_a_ratio"
    if invert:
        return turned, turned_interval, None
    return float(value), ratio_interval(interval), None
