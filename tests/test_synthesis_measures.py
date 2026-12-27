"""Effect-measure families for the synthesis view, and turning a ratio around."""
import math

import pytest

from living_evidence.tools.synthesis.measures import (
    invert_ratio, is_subdistribution, is_unadjusted, measure_family,
)


@pytest.mark.parametrize("label,family", [
    ("HR", "HR"), ("sHR", "HR"), ("aHR", "HR"), ("adjusted hazard ratio", "HR"),
    ("Adjusted hazard ratio", "HR"), ("Hazard ratio", "HR"), ("hazard ratio", "HR"),
    ("RR", "RR"), ("aRR", "RR"), ("risk ratio", "RR"),
    ("OR", "OR"), ("aOR", "OR"),
    ("rate ratio", "IRR"), ("IRR", "IRR"), ("aIRR", "IRR"),
    # Not ratios the comparison view shows: kept, but in "other".
    ("RD", "other"), ("RD (%)", "other"), ("risk difference", "other"),
    ("incidence rate", "other"), ("proportion", "other"), ("E-value", "other"),
    ("ARR", "other"), ("arr", "other"), ("PR", "other"), ("RR and OR", "other"),
    ("", "other"), (None, "other"),
])
def test_every_effect_label_maps_to_its_family(label, family):
    assert measure_family(label) == family


def test_subdistribution_hazard_ratios_are_marked():
    assert is_subdistribution("sHR") and is_subdistribution("subdistribution hazard ratio")
    assert not is_subdistribution("HR") and not is_subdistribution(None)


def test_inverting_a_ratio_swaps_and_inverts_the_bounds():
    value, interval = invert_ratio(0.5, [0.25, 0.8])
    assert value == pytest.approx(2.0)
    assert interval == pytest.approx([1.25, 4.0])


def test_an_interval_given_high_to_low_still_comes_back_low_to_high():
    value, interval = invert_ratio(2.0, [4.0, 1.25])
    assert value == pytest.approx(0.5) and interval == pytest.approx([0.25, 0.8])


@pytest.mark.parametrize("interval", [None, [], [0.25], [0.25, None], [0.0, 0.8], [-1, 2],
                                      "0.25-0.8", [0.25, 0.5, 0.8]])
def test_an_unusable_interval_is_dropped_not_invented(interval):
    value, inverted = invert_ratio(0.5, interval)
    assert value == pytest.approx(2.0) and inverted is None


@pytest.mark.parametrize("value", [0, 0.0, -1.2, None, "0.5", math.inf, math.nan, True])
def test_a_value_that_is_not_a_positive_number_is_never_inverted(value):
    assert invert_ratio(value, [0.25, 0.8]) == (None, None)


@pytest.mark.parametrize("label,family,unadjusted", [
    ("Crude HR", "HR", True), ("crude hazard ratio", "HR", True), ("uOR", "OR", True), ("uHR", "HR", True),
    ("Unadjusted RR", "RR", True), ("Univariable HR", "HR", True), ("HR (crude)", "HR", True),
    ("OR, unadjusted", "OR", True),
    ("Multivariable HR", "HR", False), ("Multivariate-adjusted OR", "OR", False), ("Weighted HR", "HR", False),
    ("IPTW-weighted HR", "HR", False), ("Fully adjusted HR", "HR", False), ("HR", "HR", False),
    ("aHR4", "HR", False), ("SDHR", "HR", False),                    # a footnote mark; subdistribution
    # Still not ratios the comparison view shows, whatever word stands in front.
    ("Crude rate", "other", False), ("Weighted mean difference", "other", False), ("uROR", "other", False),
    ("Reporting odds ratio", "other", False), ("Crude risk difference", "other", False),
    ("Relative risk reduction", "other", False), ("Absolute risk", "other", False)])
def test_a_ratio_is_recognised_with_the_word_for_its_model_in_front(label, family, unadjusted):
    assert measure_family(label) == family and is_unadjusted(label) is unadjusted


def test_sdhr_is_a_subdistribution_hazard_ratio():
    assert is_subdistribution("SDHR") and not is_subdistribution("aHR4")
