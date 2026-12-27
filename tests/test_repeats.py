"""Finding the same estimate recorded more than once in one study: a repeat, a conflict
between two places in the paper, or two results that only look alike."""
import pytest

from living_evidence.tools.claims.repeats import compare, find_repeats, place
from living_evidence.tools.schema.models import (
    Claim, EstimateAttributes, EvidenceSpan, Facet, Finding)

T2D = "Adults with type 2 diabetes"


def claim(cid="c_1", *, study="s_1", drug="GLP-1 receptor agonists", versus="insulin", population=T2D,
          outcome="Ovarian cancer", effect="HR", value=0.52, ci=(0.37, 0.74), time=None, analysis=None,
          group=None, section="## Results"):
    return Claim(
        claim_id=cid, study_id=study, frame="PICO", intervention=Facet(label=drug),
        comparator=Facet(label=versus) if versus else None, outcome=Facet(label=outcome),
        population=Facet(label=population),
        finding=Finding(effect=effect, value=value, ci=list(ci) if ci else None, quote="q"),
        estimate_attributes=EstimateAttributes(time_frame=time, analysis_id=analysis,
                                               analysis_population=group),
        evidence=[EvidenceSpan(field="finding", quote="q", chunk_id="ch", section=section,
                               document_sha256="d")])


SAME = [
    dict(drug="GLP-1RA use (semaglutide, liraglutide, exenatide)", versus="Prescribed insulin"),
    dict(population="Patients aged ≥18 years with T2DM without prior cancer in the United States"),
    dict(outcome="Incident ovarian cancer (ICD-10: C56)"), dict(outcome="Ovarian malignancy"),
    dict(effect="Adjusted hazard ratio"), dict(time="Up to 15 years from index event"),
    dict(analysis="Primary analysis", group="Propensity score matched cohort"),
]
DIFFERENT = [
    dict(study="s_2"), dict(value=0.53), dict(effect="OR"), dict(outcome="Breast cancer"),
    dict(versus="metformin"), dict(drug="SGLT2 inhibitors"), dict(drug="insulin", versus="GLP-1RA"),
    dict(population="Women with type 1 diabetes"),
]
UNSURE = [
    dict(population="Women with type 2 diabetes"), dict(population="Adults with T2D and BMI ≥30"),
    dict(population="Adults aged ≥65 years with type 2 diabetes"),
    dict(population="Adults with type 2 diabetes not using insulin"),
    dict(drug="Semaglutide"), dict(drug="GLP-1 RA use for more than 12 months"),
    dict(analysis="Sensitivity analysis excluding the first year"),
    dict(analysis="Unadjusted model"), dict(outcome="Serous ovarian cancer"),
]


@pytest.mark.parametrize("change", SAME)
def test_the_same_estimate_in_other_words_is_a_repeat(change):
    base = {"time": "up to 15 years"} if "time" in change else {}
    assert compare(claim(**base), claim("c_2", **change)).kind == "repeat"


@pytest.mark.parametrize("change", DIFFERENT + UNSURE)
def test_another_comparison_or_population_is_never_a_repeat(change):
    found = compare(claim(), claim("c_2", **change))
    assert found is None or found.kind == "possible"


@pytest.mark.parametrize("change", UNSURE)
def test_when_in_doubt_both_are_kept_and_listed(change):
    assert compare(claim(), claim("c_2", **change)).kind == "possible"


def test_opposite_subgroups_with_the_same_numbers_are_not_even_possible():
    assert compare(claim(population="Women with T2D"), claim("c_2", population="Men with T2D")) is None
    assert compare(claim(time="1 year"), claim("c_2", time="5 years")).kind == "possible"
    assert compare(claim(time="69 months"), claim("c_2", time="median 5.8 years")).kind == "repeat"


def test_another_interval_for_the_same_estimate_is_a_conflict():
    assert compare(claim(), claim("c_2", ci=(0.03, 0.74))).kind == "conflict"
    # Both bounds differ: as likely another model as a misprint.
    assert compare(claim(), claim("c_2", ci=(0.30, 0.80))).kind == "possible"
    assert compare(claim(), claim("c_2", ci=None)).kind == "no_interval"
    assert compare(claim(), claim("c_2", ci=(0.03, 0.74), population="Women with T2D")) is None


def test_the_same_numbers_printed_with_fewer_decimals():
    full = claim(value=0.942, ci=(0.856, 1.036))
    assert compare(full, claim("c_2", value=0.94, ci=(0.86, 1.04))).kind == "rounded"
    assert compare(full, claim("c_2", value=0.95, ci=(0.86, 1.04))) is None


def test_one_is_kept_with_every_place_it_was_found():
    groups = find_repeats([
        claim("c_img", section="## Figures and tables read from images"),
        claim("c_txt", time="15 years", analysis="Primary analysis"),
        claim("c_abs", section="# Title"), claim("c_other", outcome="Breast cancer")])
    assert len(groups["groups"]) == 1
    group = groups["groups"][0]
    assert group["keep"] == "c_txt" and {m["claim_id"] for m in group["others"]} == {"c_img", "c_abs"}
    assert {m["place"] for m in group["others"]} == {"figure or table image", "text"}


def test_in_a_conflict_the_interval_that_fits_the_estimate_is_kept():
    # 0.52 lies midway (on the ratio scale) between 0.37 and 0.74, not between 0.03 and 0.74.
    groups = find_repeats([claim("c_text", ci=(0.03, 0.74), time="15 years"),
                           claim("c_image", section="## Figures and tables read from images")])
    group = groups["groups"][0]
    assert group["keep"] == "c_image" and group["others"][0]["kind"] == "conflict"


def test_a_vague_finding_does_not_join_two_subgroups():
    groups = find_repeats([claim("c_w", population="Women with T2D"), claim("c_m", population="Men with T2D"),
                           claim("c_all")])
    assert groups["groups"] == [] and len(groups["possible"]) == 2


@pytest.mark.parametrize("one, two", [
    (dict(analysis="Model 2"), dict(analysis="Model 3")),
    (dict(analysis="landmark_6mo", group="Landmark analysis at 6 months"),
     dict(analysis="landmark_12mo", group="Landmark analysis at 12 months")),
    (dict(group="Age >= 65"), dict(group="eGFR < 60")),
    (dict(population="Adults with T2D without chronic kidney disease"),
     dict(population="Adults with T2D without heart failure")),
    (dict(versus="All comparators (exenatide, metformin, sulfonylureas)"),
     dict(versus="All comparators except exenatide (metformin, sulfonylureas)")),
    (dict(analysis="Overall"), dict(analysis="Period 2015-2025")),
    (dict(analysis="on treatment"), dict(analysis="on_treatment_tirzepatide")),
    (dict(analysis="subgroup"), dict(analysis="subgroup adjusted for covariates")),
])
def test_findings_that_differ_only_in_the_analysis_are_never_set_aside(one, two):
    for ci in ((0.37, 0.74), (0.37, 0.75)):
        found = compare(claim(**one), claim("c_2", ci=ci, **two))
        assert found is None or found.kind == "possible"


def test_the_ovarian_interval_that_differs_between_text_and_figure():
    text = claim(drug="GLP-1 receptor agonist use without concurrent insulin", ci=(0.03, 0.74),
                 versus="Insulin use without concurrent GLP-1 receptor agonist", time="Up to 15 years",
                 population="Patients with type 2 diabetes with no prior diagnosis of obesity-associated cancers")
    image = claim("c_2", drug="Prescribed glucagon-like peptide 1 receptor agonist (GLP-1RA) but not insulin",
                  versus="Prescribed insulin but not GLP-1RA", time="15 years",
                  population="Patients with T2D without prior diagnosis of 13 obesity-associated cancers")
    assert compare(text, image).kind == "conflict"


@pytest.mark.parametrize("one, two", [
    (dict(versus="No GLP-1RA treatment"), dict(versus="GLP-1RA nonusers")),
    (dict(versus="No GLP-1RA use (propensity-matched controls with obesity)"), dict(versus="No GLP-1RA use")),
    (dict(outcome="Lung cancer, adenocarcinoma subtype"), dict(outcome="Adenocarcinoma of the lung")),
    (dict(outcome="Malignancies of the thyroid gland"), dict(outcome="Thyroid cancer incidence")),
])
def test_more_wordings_of_the_same_thing(one, two):
    assert compare(claim(**one), claim("c_2", **two)).kind == "repeat"


def test_the_kept_interval_is_the_one_the_estimate_can_belong_to():
    # 0.76 fits 0.59-0.99, not 0.56-0.99; 0.93 fits both 0.90-0.96 and 0.90-0.97.
    groups = find_repeats([claim("c_a", value=0.76, ci=(0.56, 0.99), time="10 years"),
                           claim("c_b", value=0.76, ci=(0.59, 0.99))])["groups"]
    assert groups[0]["keep"] == "c_b"
    groups = find_repeats([claim("c_a", value=0.93, ci=(0.90, 0.97), time="10 years"),
                           claim("c_b", value=0.93, ci=(0.90, 0.96))])["groups"]
    assert groups[0]["keep"] == "c_a"            # one each and both fit: the fuller one


def test_between_two_plausible_intervals_the_one_printed_most_often_is_kept():
    groups = find_repeats([claim("c_t", value=0.93, ci=(0.90, 0.97), time="10 years", analysis="Primary")] + [
        claim(f"c_{i}", value=0.93, ci=(0.90, 0.96)) for i in range(3)])["groups"]
    assert len(groups) == 1 and groups[0]["keep"] == "c_0"
    assert sorted(o["kind"] for o in groups[0]["others"]) == ["conflict", "repeat", "repeat"]


def row(cid, ci, quote, section="## Discussion", **kw):
    made = claim(cid, ci=ci, section=section, **kw)
    return made.model_copy(update={"finding": made.finding.model_copy(update={"quote": quote})})


def test_a_table_row_is_a_table_whatever_heading_the_pdf_put_it_under():
    assert place(row("c_a", (0.4, 0.7), "GLP-1 RA | 84 | 14 | 10.65 (-3.88, 25.06)")) == "table"
    assert place(row("c_a", (0.4, 0.7), "Overall | 0.52", section="## Table 2 (continued)")) == "table 2 (continued)"
    prose = "Compared with non-use, GLP-1 RA use was associated with a modest reduction in overall cancer"
    assert place(row("c_a", (0.4, 0.7), prose, section="## Table 2 (continued)")) == "text"


@pytest.mark.parametrize("quote,section", [
    ("GLP-1 RA | 84 | 14 | 0.60 (0.51, 0.71)", "## Discussion"),
    ("HR 0.60 (0.51-0.71)", "## Figures and tables read from images")])
def test_a_table_or_figure_wins_over_text_when_nothing_else_decides(quote, section):
    pair = [claim("c_txt", value=0.6, ci=(0.51, 0.70), time="10 years", analysis="Primary"),
            row("c_tab", (0.51, 0.71), quote, section=section, value=0.6)]
    assert find_repeats(pair)["groups"][0]["keep"] == "c_tab"


def test_an_interval_printed_more_often_still_wins_over_a_table():
    found = find_repeats([claim("c_1", value=0.6, ci=(0.51, 0.70)), claim("c_2", value=0.6, ci=(0.51, 0.70)),
                          row("c_tab", (0.51, 0.71), "x | 0.60 (0.51, 0.71)", value=0.6)])
    assert found["groups"][0]["keep"] in ("c_1", "c_2")


def test_a_match_without_an_interval_is_a_repeat_of_the_one_with_it():
    bare = claim("c_bare", ci=None, time="15 years", analysis="Primary")
    found = find_repeats([bare, claim("c_full")], reviewed=[bare.content_key])
    assert found["possible"] == [] and found["groups"][0]["keep"] == "c_full"
    assert found["groups"][0]["others"][0]["kind"] == "no_interval"


def test_a_match_without_an_interval_is_not_tied_to_one_of_two_different_results():
    found = find_repeats([claim("c_bare", ci=None), claim("c_a", ci=(0.37, 0.74)), claim("c_b", ci=(0.30, 0.90))])
    assert found["groups"] == []
    assert sum("one has no interval" in p["doubts"] for p in found["possible"]) == 2


def test_a_time_window_given_on_one_side_only_is_marked():
    def marks(*claims):
        return [o.get("one_time_window", False) for o in find_repeats(claims)["groups"][0]["others"]]
    assert marks(claim("c_a", time="15 years"), claim("c_b")) == [True]
    assert marks(claim("c_a", time="15 years"), claim("c_b", time="15-year")) == [False]
    assert marks(claim("c_a"), claim("c_b")) == [False]
