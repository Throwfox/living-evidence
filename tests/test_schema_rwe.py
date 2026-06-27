from living_evidence.tools.schema.models import (
    Claim, Facet, RWEMethods, CountSet,
)


def test_rwe_methods_holds_design_and_counts():
    r = RWEMethods(
        data_source_name="Optum Clinformatics",
        data_source_version="2023Q4", data_source_region="US",
        study_period="2013-2022",
        comparator_type="active_comparator",
        design_features=["new_user", "active_comparator"],
        exposure_window="90d", washout_window="365d",
        follow_up_start="index+1d", follow_up_exit="event|disenroll|death",
        confounders=["age", "sex", "HbA1c", "BMI"],
        covariate_assessment_window="365d pre-index",
        confounding_adjustment_method="PS overlap weighting",
        analytic_method="Cox proportional hazards",
        missing_data_handling="complete case",
        sensitivity_analyses=["E-value", "alt exposure window"],
        subgroup_analyses=["by baseline BMI"],
        negative_control_analyses=["negative-control outcome: appendicitis"],
        counts=CountSet(n_exposed=12000, n_comparator=12000, n_events=310),
    )
    assert r.comparator_type == "active_comparator"
    assert r.confounding_adjustment_method == "PS overlap weighting"
    assert r.counts.n_events == 310
    assert "E-value" in r.sensitivity_analyses


def test_claim_rwe_optional_defaults_none():
    c = Claim(claim_id="c_x", study_id="s_x", frame="PICO",
              intervention=Facet(label="i"), outcome=Facet(label="o"),
              population=Facet(label="p"))
    assert c.rwe is None
