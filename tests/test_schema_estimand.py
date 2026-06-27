from living_evidence.tools.schema.models import Estimand


def test_estimand_has_five_ich_attributes():
    e = Estimand(treatment_strategy="semaglutide 1mg weekly",
                 variable_endpoint="incident colorectal cancer at 5y",
                 population_summary_measure="hazard ratio",
                 intercurrent_event_strategy="treatment_policy",
                 intercurrent_events=["discontinuation", "rescue medication"],
                 time_zero="first prescription", causal_contrast="ITT")
    assert e.variable_endpoint == "incident colorectal cancer at 5y"
    assert e.population_summary_measure == "hazard ratio"
    assert e.intercurrent_events == ["discontinuation", "rescue medication"]


def test_estimand_legacy_fields_still_default_none():
    e = Estimand()
    assert e.variable_endpoint is None
    assert e.population_summary_measure is None
    assert e.intercurrent_events == []
