"""Deciding which way round an estimate is, and showing it as index versus comparator."""
import pytest

from living_evidence.tools.synthesis.direction import (
    DirectionInput, decide_direction, express_as_index,
)


def _input(**overrides):
    base = dict(stated=None, label=None, states_comparison=False, has_comparator=True,
                intervention_is_index=True, comparator_is_index=False,
                study_single_comparison=False, study_reference_is_comparator=None)
    return DirectionInput(**{**base, **overrides})


def test_wording_decides_when_it_is_clear():
    d = decide_direction(_input(stated="as_listed", label="as_listed", states_comparison=True))
    assert (d.orientation, d.source, d.invert) == ("as_listed", "wording", False)


def test_the_label_alone_is_wording_too():
    d = decide_direction(_input(label="reversed"))
    assert (d.orientation, d.source, d.invert) == ("reversed", "wording", True)


def test_two_readings_that_disagree_leave_direction_unknown_with_no_fallback():
    d = decide_direction(_input(stated="as_listed", label="reversed", states_comparison=True,
                                study_single_comparison=True, study_reference_is_comparator=True))
    assert (d.orientation, d.source, d.reason, d.invert) == (None, "unknown", "conflict", None)


def test_study_design_is_used_when_nothing_is_stated_and_the_study_has_one_comparison():
    d = decide_direction(_input(study_single_comparison=True, study_reference_is_comparator=True))
    assert (d.orientation, d.source, d.invert) == ("as_listed", "from_study_design", False)
    d = decide_direction(_input(study_single_comparison=True, study_reference_is_comparator=False))
    assert (d.orientation, d.source, d.invert) == ("reversed", "from_study_design", True)


def test_several_comparisons_in_the_study_leave_direction_unknown():
    d = decide_direction(_input(study_single_comparison=False, study_reference_is_comparator=True))
    assert (d.source, d.reason) == ("unknown", "several_comparisons")


def test_the_studys_other_findings_for_the_same_comparison_name_the_reference():
    # Which arm is the reference, whatever the effect: nothing here looks at the value.
    d = decide_direction(_input(others_reference_is_comparator=True))
    assert (d.orientation, d.source, d.invert) == ("as_listed", "from_other_findings", False)
    d = decide_direction(_input(others_reference_is_comparator=False))
    assert (d.orientation, d.source, d.invert) == ("reversed", "from_other_findings", True)


@pytest.mark.parametrize("given,reason", [
    (dict(stated="as_listed", label="reversed", states_comparison=True), "conflict"),
    (dict(states_comparison=True), "stated_comparison_unread")])
def test_other_findings_never_override_the_findings_own_wording(given, reason):
    d = decide_direction(_input(others_reference_is_comparator=True, **given))
    assert (d.source, d.reason) == ("unknown", reason)
    clear = decide_direction(_input(label="reversed", others_reference_is_comparator=True))
    assert (clear.orientation, clear.source) == ("reversed", "wording")


def test_no_study_level_answer_leaves_direction_unknown():
    d = decide_direction(_input(study_single_comparison=True, study_reference_is_comparator=None))
    assert (d.source, d.reason) == ("unknown", "not_stated")


def test_a_stated_comparison_that_could_not_be_read_gets_no_fallback():
    # The owner's rule covers findings that state no comparison, not ones whose
    # statement could not be matched to the arms.
    d = decide_direction(_input(states_comparison=True, study_single_comparison=True,
                                study_reference_is_comparator=True))
    assert (d.source, d.reason) == ("unknown", "stated_comparison_unread")


def test_a_finding_with_no_comparator_is_never_given_a_direction():
    d = decide_direction(_input(has_comparator=False, label="as_listed",
                                study_single_comparison=True, study_reference_is_comparator=True))
    assert (d.orientation, d.source, d.reason, d.invert) == (None, "unknown", "no_comparator", None)


@pytest.mark.parametrize("orientation,comparator_is_index,invert", [
    ("as_listed", False, False),     # GLP-1 RA vs DPP-4i, reported that way
    ("reversed", False, True),       # arms listed GLP-1 RA / DPP-4i, ratio is DPP-4i vs GLP-1 RA
    ("as_listed", True, True),       # arms listed DPP-4i / GLP-1 RA, ratio is DPP-4i vs GLP-1 RA
    ("reversed", True, False),       # arms listed DPP-4i / GLP-1 RA, ratio is GLP-1 RA vs DPP-4i
])
def test_inversion_depends_on_orientation_and_on_which_arm_is_the_index_drug(
        orientation, comparator_is_index, invert):
    d = decide_direction(_input(label=orientation, intervention_is_index=not comparator_is_index,
                                comparator_is_index=comparator_is_index))
    assert d.invert is invert


def test_when_both_or_neither_arm_is_the_index_drug_there_is_nothing_to_turn_round():
    both = decide_direction(_input(label="as_listed", comparator_is_index=True))
    neither = decide_direction(_input(label="as_listed", intervention_is_index=False))
    assert both.invert is None and neither.invert is None
    assert both.orientation == "as_listed"          # the orientation is still known


def test_a_study_reporting_one_comparison_both_ways_is_read_finding_by_finding():
    one = decide_direction(_input(label="as_listed"))
    other = decide_direction(_input(label="reversed"))
    assert (one.invert, other.invert) == (False, True)


def test_expressing_as_index_versus_comparator():
    assert express_as_index(0.5, [0.25, 0.8], invert=False) == (0.5, [0.25, 0.8], None)
    value, interval, problem = express_as_index(0.5, [0.25, 0.8], invert=True)
    assert value == pytest.approx(2.0) and interval == pytest.approx([1.25, 4.0]) and problem is None


@pytest.mark.parametrize("interval", [None, [0.25], [0.0, 0.8], "0.25-0.8"])
def test_an_unusable_interval_is_dropped_whichever_way_round(interval):
    assert express_as_index(0.5, interval, invert=False) == (0.5, None, None)
    value, inverted, problem = express_as_index(0.5, interval, invert=True)
    assert value == pytest.approx(2.0) and inverted is None and problem is None


@pytest.mark.parametrize("value", [0, -0.4, None, float("nan")])
@pytest.mark.parametrize("invert", [False, True])
def test_a_value_that_cannot_be_a_ratio_is_flagged_and_never_inverted(value, invert):
    assert express_as_index(value, [0.2, 0.9], invert=invert) == (None, None, "not_a_ratio")
