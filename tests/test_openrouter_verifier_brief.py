from living_evidence.agent.openrouter_verifier import _claim_brief
from living_evidence.tools.schema.models import (
    Claim, Facet, Finding, GradeAssessment, RWEMethods, CountSet,
)


def _claim(**extra):
    base = dict(claim_id="c_1", study_id="s_1", frame="PICO",
                intervention=Facet(label="GLP-1 RA"), outcome=Facet(label="CRC"),
                population=Facet(label="T2D"),
                finding=Finding(effect="HR", value=0.78, ci=[0.65, 0.94]))
    base.update(extra)
    return Claim(**base)


def test_brief_includes_grade_overall_and_n():
    brief = _claim_brief(_claim(grade=GradeAssessment(overall_certainty="moderate",
                                                       n_studies=7, n_participants=58000)))
    assert "moderate" in brief
    assert "7" in brief


def test_brief_includes_rwe_counts_and_data_source():
    brief = _claim_brief(_claim(rwe=RWEMethods(data_source_name="Optum",
                                               counts=CountSet(n_events=310))))
    assert "Optum" in brief
    assert "310" in brief


def test_brief_without_new_fields_unchanged_shape():
    brief = _claim_brief(_claim())
    assert "GLP-1 RA" in brief and "CRC" in brief   # core still present
