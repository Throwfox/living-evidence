from living_evidence.agent.openrouter_verifier import _claim_brief
from living_evidence.agent import openrouter_verifier
from living_evidence.tools.schema.models import (
    Claim, EstimateAttributes, Facet, Finding, GradeAssessment, RWEMethods, CountSet,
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


def test_brief_says_which_subgroup_and_time_window_the_result_is_for():
    # Label rule 6 keeps the subgroup and the time window out of the four labels. Without
    # them in the brief the verifier called correctly labelled subgroup results a mismatch:
    # 17 of the 18 mismatches of one development paper were verified once it could see them.
    brief = _claim_brief(_claim(estimate_attributes=EstimateAttributes(
        analysis_population="male patients", time_frame="5 years")))
    assert "analysis_population='male patients'" in brief and "time_frame='5 years'" in brief
    only_subgroup = _claim_brief(_claim(estimate_attributes=EstimateAttributes(analysis_population="BMI >40 kg/m\u00b2")))
    assert "analysis_population='BMI >40 kg/m\u00b2'" in only_subgroup and "time_frame=None" in only_subgroup
    assert "analysis_population" not in _claim_brief(_claim())                      # nothing to say: brief as before
    assert "analysis_population" not in _claim_brief(_claim(estimate_attributes=EstimateAttributes()))


def test_the_verifier_is_told_to_read_the_labels_with_the_subgroup_and_time_window():
    system = openrouter_verifier._SYSTEM
    assert "the claim says so in analysis_population" in system and "time window in time_frame" in system
    assert openrouter_verifier.PROMPT_VERSION == "claim-verification-v5-analysis-in-brief"



def test_brief_names_the_analysis_when_the_extractor_named_it():
    # The verifier read analysis_population "Propensity score matched cohort" as the primary
    # analysis and rejected a correctly named complementary-model result (dev W2-03).
    brief = _claim_brief(_claim(estimate_attributes=EstimateAttributes(
        analysis_id="Complementary analysis - diabetes-severity model",
        analysis_population="Propensity score matched cohort", time_frame="1 year follow-up")))
    assert brief.index("time_frame='1 year follow-up'") < \
        brief.index("analysis_id='Complementary analysis - diabetes-severity model'")
    only_id = _claim_brief(_claim(estimate_attributes=EstimateAttributes(analysis_id="Primary analysis")))
    assert "analysis_id='Primary analysis'" in only_id and "analysis_population" not in only_id
    # no analysis named: the brief is as it was (claims without it keep their prompt)
    assert "analysis_id" not in _claim_brief(_claim(estimate_attributes=EstimateAttributes(
        analysis_population="male patients", time_frame="5 years")))
