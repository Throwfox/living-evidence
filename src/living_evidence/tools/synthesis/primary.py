"""Choosing the one estimate a study contributes to a question.

A study often reports several estimates for the same question. The rules below
are applied in order; the first rule on which the best candidate beats the
runner-up is recorded as the reason, so the dashboard can show why an estimate
was picked. Only estimates that can be compared (a ratio with a known
direction) should be passed in; the caller decides that.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

# The rules, in the order they are applied.
RULES = ("level", "analysis_type", "whole_population", "adjustment",
         "authors_call_it_primary", "reported_in_abstract", "earliest_in_paper", "arbitrary")

_ANALYSIS_TYPE = {"main": 0, "unclear": 1, "subgroup": 2, "sensitivity": 3}
_POPULATION_SCOPE = {"whole": 0, "unclear": 1, "subgroup": 2}
_ADJUSTMENT = {"fully_adjusted": 0, "partly_adjusted": 1, "unclear": 2, "unadjusted": 3}
_YES_UNKNOWN_NO = {True: 0, None: 1, False: 2}


@dataclass(frozen=True)
class Candidate:
    claim_id: str
    # False when the estimate is narrower than the question on any axis.
    at_question_level: bool = True
    # True when it is narrower because it is for a single drug within the class.
    single_drug: bool = False
    analysis_type: str = "unclear"
    population_scope: str = "unclear"
    adjustment: str = "unclear"
    author_primary: bool | None = None
    in_abstract: bool | None = None
    position: int | None = None


@dataclass(frozen=True)
class Pick:
    claim_id: str
    decided_by: str               # a name from RULES, or "only_estimate"
    single_drug_estimate: bool    # the study offered only single-drug estimates


def _rank(candidate: Candidate) -> tuple:
    """One sortable value per rule, smaller is better, in the order of RULES."""
    return (
        0 if candidate.at_question_level else 1,
        _ANALYSIS_TYPE.get(candidate.analysis_type, 1),
        _POPULATION_SCOPE.get(candidate.population_scope, 1),
        _ADJUSTMENT.get(candidate.adjustment, 2),
        _YES_UNKNOWN_NO.get(candidate.author_primary, 1),
        _YES_UNKNOWN_NO.get(candidate.in_abstract, 1),
        candidate.position if candidate.position is not None else float("inf"),
        candidate.claim_id,
    )


def choose_primary(candidates: Sequence[Candidate]) -> Pick | None:
    """The study's estimate for a question, and the rule that decided it."""
    if not candidates:
        return None
    ordered = sorted(candidates, key=_rank)
    best = ordered[0]
    if len(ordered) == 1:
        decided_by = "only_estimate"
    else:
        first, second = _rank(best), _rank(ordered[1])
        decided_by = next(rule for rule, a, b in zip(RULES, first, second) if a != b)
    no_class_level = not any(c.at_question_level for c in candidates)
    return Pick(claim_id=best.claim_id, decided_by=decided_by,
                single_drug_estimate=no_class_level and best.single_drug)
