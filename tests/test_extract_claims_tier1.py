from living_evidence.tools.extract.claims import build_claims


def _base_draft(**extra):
    d = {
        "outcome": {"label": "colorectal cancer", "quote": "CRC", "confidence": 0.9},
        "population": {"label": "T2D", "quote": "type 2 diabetes", "confidence": 0.9},
        "intervention": {"label": "GLP-1 RA", "quote": "GLP-1", "confidence": 0.9},
        "finding": {"effect": "HR", "value": 1.0, "quote": "HR 1.0"},
        "claim_relevance": {"disposition": "protocol_specific", "reason": "in scope"},
    }
    d.update(extra)
    return d


def test_grade_mapped_and_certainty_derived():
    draft = _base_draft(grade={
        "overall_certainty": "moderate",
        "risk_of_bias": {"level": "serious", "reason": "unblinded"},
        "n_studies": 7, "n_participants": 58000,
        "relative_effect": {"effect": "HR", "value": 0.78, "ci": [0.65, 0.94]},
        "absolute_effect": {"baseline_risk": 120, "with_intervention": 94,
                            "risk_difference": -26, "unit": "per 1000"},
    })
    [c] = build_claims("s_1", [draft], study_type="synthesis")
    assert c.grade.overall_certainty == "moderate"
    assert c.grade.risk_of_bias.reason == "unblinded"
    assert c.grade.relative_effect.value == 0.78
    assert c.grade.absolute_effect.risk_difference == -26.0
    assert c.grade_certainty == "moderate"   # derived from grade.overall_certainty


def test_facet_code_list_and_validation_mapped():
    draft = _base_draft()
    draft["outcome"]["code_list"] = ["ICD-10:C18", "ICD-10:C19"]
    draft["outcome"]["validation"] = "PPV 0.93"
    [c] = build_claims("s_1", [draft], study_type="primary")
    assert c.outcome.code_list == ["ICD-10:C18", "ICD-10:C19"]
    assert c.outcome.validation == "PPV 0.93"


def test_rwe_block_mapped():
    draft = _base_draft(rwe={
        "data_source_name": "Optum", "comparator_type": "active_comparator",
        "confounding_adjustment_method": "PS weighting",
        "confounders": ["age", "sex"],
        "counts": {"n_exposed": 100, "n_comparator": 100, "n_events": 10},
        "negative_control_analyses": ["neg-control outcome"],
    })
    [c] = build_claims("s_1", [draft], study_type="primary")
    assert c.rwe.data_source_name == "Optum"
    assert c.rwe.counts.n_events == 10
    assert c.rwe.confounders == ["age", "sex"]


def test_estimand_five_attributes_mapped():
    draft = _base_draft(estimand={
        "treatment_strategy": "sema 1mg", "variable_endpoint": "incident CRC 5y",
        "population_summary_measure": "hazard ratio",
        "intercurrent_event_strategy": "treatment_policy",
        "intercurrent_events": ["discontinuation"],
        "time_zero": "first rx", "causal_contrast": "ITT"})
    [c] = build_claims("s_1", [draft], study_type="primary")
    assert c.estimand.variable_endpoint == "incident CRC 5y"
    assert c.estimand.intercurrent_events == ["discontinuation"]
    assert not c.needs_review   # all enum values valid


def test_invalid_estimand_enum_flags_review_but_keeps_value():
    draft = _base_draft(estimand={"intercurrent_event_strategy": "made_up_strategy",
                                  "causal_contrast": "as-treated"})
    [c] = build_claims("s_1", [draft], study_type="primary")
    assert c.estimand.intercurrent_event_strategy == "made_up_strategy"  # value kept
    assert c.needs_review
    assert any("intercurrent_event_strategy" in r for r in c.review_reasons)
    assert any("causal_contrast" in r for r in c.review_reasons)


def test_no_new_fields_is_backward_compatible():
    [c] = build_claims("s_1", [_base_draft()], study_type="primary")
    assert c.grade is None and c.rwe is None
    assert not c.needs_review
