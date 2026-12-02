""""aRR" is an adjusted relative risk (a ratio around 1), not an absolute risk
reduction. Reading it as the latter turned every harmful aRR into a decrease."""
import pytest

from living_evidence.tools.mismatch.effect_measures import (
    assess_effect_direction, resolve_effect_measure,
)


@pytest.mark.parametrize("label", ["aRR", "a-RR", "adjusted RR", "Adjusted relative risk",
                                   "adjusted risk ratio", "aRR (95% CI)"])
def test_adjusted_relative_risk_is_a_ratio(label):
    spec = resolve_effect_measure(label)
    assert spec is not None and spec.code == "RR"
    assert spec.scale == "ratio" and spec.null_value == 1.0


def test_harmful_adjusted_relative_risk_reads_as_an_increase():
    assert assess_effect_direction("aRR", 1.20, [1.05, 1.40])["direction"] == "increase"


def test_protective_adjusted_relative_risk_reads_as_a_decrease():
    assert assess_effect_direction("aRR", 0.80, [0.70, 0.92])["direction"] == "decrease"


def test_adjusted_relative_risk_spanning_one_is_uncertain():
    assert assess_effect_direction("aRR", 0.95, [0.80, 1.10])["direction"] == "uncertain"


@pytest.mark.parametrize("label", ["ARR", "absolute risk reduction", "Absolute Risk Reduction"])
def test_absolute_risk_reduction_keeps_its_own_meaning(label):
    spec = resolve_effect_measure(label)
    assert spec is not None and spec.code == "ARR" and spec.scale == "difference"
    # A positive absolute risk reduction means fewer events.
    assert assess_effect_direction(label, 0.02, [0.01, 0.03])["direction"] == "decrease"


@pytest.mark.parametrize("label", ["arr", "Arr"])
def test_a_spelling_that_could_be_either_is_left_undetermined(label):
    assert resolve_effect_measure(label) is None
    assert assess_effect_direction(label, 1.2, [1.05, 1.4])["direction"] == "unknown"


@pytest.mark.parametrize("label,code", [("aIRR", "IRR"), ("adjusted rate ratio", "IRR"),
                                         ("adjusted incidence rate ratio", "IRR"),
                                         ("aHR", "HR"), ("aOR", "OR")])
def test_other_adjusted_ratios_resolve_to_their_family(label, code):
    assert resolve_effect_measure(label).code == code
