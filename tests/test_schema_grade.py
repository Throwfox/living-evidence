from living_evidence.tools.schema.models import (
    Claim, Facet, GradeAssessment, GradeDomain, AbsoluteEffect, Finding,
)


def test_grade_assessment_holds_domains_and_effects():
    g = GradeAssessment(
        overall_certainty="moderate",
        risk_of_bias=GradeDomain(level="serious", reason="unblinded outcome"),
        imprecision=GradeDomain(level="none"),
        large_effect=GradeDomain(level="yes"),
        relative_effect=Finding(effect="HR", value=0.78, ci=[0.65, 0.94]),
        absolute_effect=AbsoluteEffect(baseline_risk=120.0, with_intervention=94.0,
                                       risk_difference=-26.0, unit="per 1000"),
        n_studies=7, n_participants=58000,
    )
    assert g.overall_certainty == "moderate"
    assert g.risk_of_bias.reason == "unblinded outcome"
    assert g.relative_effect.value == 0.78
    assert g.absolute_effect.risk_difference == -26.0
    assert g.n_studies == 7


def test_claim_accepts_structured_grade_and_keeps_certainty_string():
    c = Claim(claim_id="c_x", study_id="s_x", frame="PICO",
              intervention=Facet(label="GLP-1 RA"), outcome=Facet(label="CRC"),
              population=Facet(label="T2D"),
              grade=GradeAssessment(overall_certainty="low"),
              grade_certainty="low")
    assert c.grade.overall_certainty == "low"
    assert c.grade_certainty == "low"


def test_claim_grade_defaults_none_backcompat():
    c = Claim(claim_id="c_x", study_id="s_x", frame="PICO",
              intervention=Facet(label="i"), outcome=Facet(label="o"),
              population=Facet(label="p"))
    assert c.grade is None
    assert c.grade_certainty is None
