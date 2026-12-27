"""Choosing the one estimate a study contributes to a question."""
import itertools

import pytest

from living_evidence.tools.synthesis.primary import RULES, Candidate, choose_primary

# A candidate that loses on every rule; each test improves one field at a time.
WORST = dict(at_question_level=False, single_drug=True, analysis_type="sensitivity",
             population_scope="subgroup", adjustment="unadjusted", author_primary=False,
             in_abstract=False, position=9000)


def _candidate(claim_id, **overrides):
    return Candidate(claim_id=claim_id, **{**WORST, **overrides})


def test_the_rules_are_applied_in_the_agreed_order():
    assert RULES == ("level", "analysis_type", "whole_population", "adjustment",
                     "authors_call_it_primary", "reported_in_abstract",
                     "earliest_in_paper", "arbitrary")


@pytest.mark.parametrize("rule,better", [
    ("level", dict(at_question_level=True, single_drug=False)),
    ("analysis_type", dict(analysis_type="main")),
    ("whole_population", dict(population_scope="whole")),
    ("adjustment", dict(adjustment="fully_adjusted")),
    ("authors_call_it_primary", dict(author_primary=True)),
    ("reported_in_abstract", dict(in_abstract=True)),
    ("earliest_in_paper", dict(position=100)),
])
def test_each_rule_decides_when_it_is_the_first_difference(rule, better):
    pick = choose_primary([_candidate("c_loser"), _candidate("c_winner", **better)])
    assert pick.claim_id == "c_winner" and pick.decided_by == rule


def test_an_earlier_rule_beats_every_later_one():
    # One candidate wins only on level; the other wins on everything after it.
    level_only = _candidate("c_level", at_question_level=True, single_drug=False)
    everything_else = _candidate("c_rest", analysis_type="main", population_scope="whole",
                                 adjustment="fully_adjusted", author_primary=True,
                                 in_abstract=True, position=1)
    pick = choose_primary([everything_else, level_only])
    assert pick.claim_id == "c_level" and pick.decided_by == "level"


def test_within_a_rule_the_order_of_values_is_fixed():
    def best(field, values):
        candidates = [_candidate(f"c_{v}", **{field: v}) for v in values]
        return choose_primary(candidates).claim_id

    assert best("analysis_type", ["sensitivity", "subgroup", "unclear", "main"]) == "c_main"
    assert best("analysis_type", ["sensitivity", "subgroup", "unclear"]) == "c_unclear"
    assert best("analysis_type", ["sensitivity", "subgroup"]) == "c_subgroup"
    assert best("adjustment", ["unadjusted", "unclear", "partly_adjusted"]) == "c_partly_adjusted"
    assert best("adjustment", ["unadjusted", "unclear"]) == "c_unclear"
    assert best("population_scope", ["subgroup", "unclear"]) == "c_unclear"


def test_unknown_answers_rank_between_yes_and_no():
    yes, unknown, no = (_candidate(f"c_{n}", author_primary=v)
                        for n, v in (("yes", True), ("unknown", None), ("no", False)))
    assert choose_primary([no, unknown]).claim_id == "c_unknown"
    assert choose_primary([unknown, yes]).claim_id == "c_yes"


def test_a_missing_position_ranks_last():
    pick = choose_primary([_candidate("c_none", position=None), _candidate("c_late", position=8000)])
    assert pick.claim_id == "c_late" and pick.decided_by == "earliest_in_paper"


def test_identical_candidates_give_the_same_pick_whatever_the_input_order():
    candidates = [_candidate(f"c_{i}") for i in (3, 1, 2)]
    picks = {choose_primary(list(order)).claim_id for order in itertools.permutations(candidates)}
    assert picks == {"c_1"}
    assert choose_primary(candidates).decided_by == "arbitrary"


def test_a_single_candidate_is_the_only_estimate():
    pick = choose_primary([_candidate("c_only", at_question_level=True, single_drug=False)])
    assert pick.claim_id == "c_only" and pick.decided_by == "only_estimate"
    assert pick.single_drug_estimate is False


def test_no_candidates_means_no_pick():
    assert choose_primary([]) is None


def test_a_pick_from_single_drug_estimates_only_is_marked():
    only_single_drugs = [_candidate("c_sema", position=10), _candidate("c_lira", position=20)]
    assert choose_primary(only_single_drugs).single_drug_estimate is True


def test_a_class_level_pick_is_not_marked_even_when_single_drug_estimates_exist():
    pick = choose_primary([_candidate("c_sema"),
                           _candidate("c_class", at_question_level=True, single_drug=False)])
    assert pick.claim_id == "c_class" and pick.single_drug_estimate is False


def test_a_narrower_outcome_is_not_called_a_single_drug_estimate():
    # Narrower because of the outcome (a subtype), not the drug.
    pick = choose_primary([_candidate("c_subtype", single_drug=False)])
    assert pick.single_drug_estimate is False
