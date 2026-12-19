"""Rule 13 (2026-12-18, the team's decision): in a study that compares groups, a
number that describes the whole cohort without splitting it by those groups is
not a claim. The extractor and the decision judge are told so; the run also drops
a number that says neither what it measures nor its interval.

Found in the PDF table test: the abstract's list of how many participants in all
developed each cancer ("renal: n = 128, 0.1%") became 15 claims, each labelled as
a GLP-1 RA vs insulin comparison, and all were verified.

Widened the same day (the team's decision): one group's own value (its share
with the outcome, its cumulative incidence) is not a claim either, even next to
the other group's value. As a claim it read "A vs B" while the number was one
group's, e.g. intervention "(unspecified)" for the non-users' 1.64%.
"""
from living_evidence.agent import dual_extractor
from living_evidence.agent.dual_extractor import DualExtractorReconciler
from living_evidence.agent.openrouter_extractor import LABEL_RULES, OpenRouterClaimExtractor
from living_evidence.tools.extract.extractor import FakeExtractor
from living_evidence.tools.pipeline.extract_run import (
    claims_signature, draft_is_one_group_value, draft_number_is_unnamed, run_extract,
)
from living_evidence.tools.schema.mdio import read_md, write_md
from living_evidence.tools.schema.models import Study, VenueType

BASE = {
    "claim_relevance": {"disposition": "protocol_specific", "reason": "matches protocol"},
    "population": {"label": "adults", "quote": "adults", "confidence": 0.9},
    "intervention": {"label": "semaglutide", "quote": "sema", "confidence": 0.9},
    "outcome": {"label": "CRC incidence", "quote": "CRC", "confidence": 0.9},
    "_review": [],
}
HR = {**BASE, "finding": {"effect": "HR", "value": 0.82, "ci": [0.71, 0.95], "quote": "HR 0.82"}}
ONE_GROUP = {**BASE, "comparator": {"label": "No GLP-1 RA use", "quote": "non-users", "confidence": 0.9},
             "finding": {"effect": "Cumulative incidence", "value": 0.0164, "ci": None,
                         "quote": "0.99% vs. 1.64%"}}
COHORT_SHARE = {**BASE, "outcome": {"label": "Renal cancer incidence", "quote": "renal", "confidence": 0.9},
                "finding": {"effect": None, "value": 0.001, "ci": None, "quote": "renal: n = 128, 0.1%"}}


def test_the_extractor_is_told_to_leave_whole_cohort_numbers_out():
    assert "13. When the study compares groups" in LABEL_RULES
    assert "describes the whole cohort" in LABEL_RULES and "baseline characteristics" in LABEL_RULES
    # one group's own value is not a claim either, even next to the other group's
    assert "one group's own value" in LABEL_RULES and "even when the Paper text gives it" in LABEL_RULES
    assert "a ratio (HR, OR, RR, IRR ...) or a difference between the groups" in LABEL_RULES
    # the example is made up, not taken from a development paper
    assert "renal: n = 128" not in LABEL_RULES and "1.9%" not in LABEL_RULES
    assert OpenRouterClaimExtractor("k", "m", label_rules=True).prompt_version == \
        "claim-extraction-v10-effect-estimates-only"


def test_the_decision_judge_drops_them_too_and_its_prompt_is_in_the_recipe():
    system = dual_extractor._DECISION_JUDGE_SYSTEM
    assert "whole cohort without splitting it by the compared groups" in system
    assert "one group's own value" in system
    assert dual_extractor._DECISION_JUDGE_PROMPT_VERSION == "claim-reconciliation-v9-decisions"


def test_the_decision_judge_never_drops_a_result_for_being_outside_scope():
    # With only "Also drop ..." added (v8), the judge dropped 36 drafts of W2-02 as
    # "out of scope: not a cancer outcome" (all-cause mortality, hepatic
    # decompensation), 22 of them gold estimates. The extractor reports such
    # results on purpose and marks claim_relevance.
    system = dual_extractor._DECISION_JUDGE_SYSTEM
    assert "Drop a draft only for one of these two reasons" in system
    assert "Never drop a draft because its outcome, population or treatment is outside Scope" in system
    assert "claim_relevance records whether it is in Scope" in system
    judge = DualExtractorReconciler("k", "a", "b", "judge", study_context=True)
    before = judge.extraction_signature("scope", "title")
    original = dual_extractor._DECISION_JUDGE_SYSTEM
    try:
        dual_extractor._DECISION_JUDGE_SYSTEM = original.replace("whole cohort", "entire cohort")
        assert judge.extraction_signature("scope", "title") != before
    finally:
        dual_extractor._DECISION_JUDGE_SYSTEM = original


def test_which_numbers_say_nothing_about_what_they_measure():
    assert draft_number_is_unnamed(COHORT_SHARE)
    assert not draft_number_is_unnamed(HR)
    # a named measure without an interval is kept (an event count, a group's rate)
    assert not draft_number_is_unnamed({"finding": {"effect": "Incidence proportion", "value": 10.3, "ci": None}})
    # an interval without a measure name is kept
    assert not draft_number_is_unnamed({"finding": {"effect": None, "value": 0.8, "ci": [0.7, 0.9]}})
    assert draft_number_is_unnamed({"finding": {"effect": "  ", "value": 0.8, "ci": [None, None]}})
    # a result in words has no number: the other filter deals with it
    assert not draft_number_is_unnamed({"finding": {"effect": None, "value": None, "ci": None}})
    assert not draft_number_is_unnamed({"finding": None}) and not draft_number_is_unnamed("x")


def test_which_numbers_belong_to_one_group():
    assert draft_is_one_group_value(ONE_GROUP)
    assert not draft_is_one_group_value(HR)
    with_comparator = {"comparator": {"label": "Insulin"}}
    for effect in ("cumulative incidence (%)", "Incidence proportion", "proportion", "event count",
                   "IR per 1000 person-year", "incidence rate", "Overall cancer incidence count"):
        assert draft_is_one_group_value({**with_comparator, "finding": {"effect": effect, "value": 1.0}}), effect
    # comparisons of groups are kept, whatever their wording
    for effect in ("HR", "adjusted hazard ratio", "rate ratio", "RD (%)", "risk difference", "IRR",
                   "absolute rate difference", "relative risk reduction", "number needed to harm",
                   "incidence rate ratio", "RRR", "E-value", "mean difference", None, ""):
        assert not draft_is_one_group_value({**with_comparator, "finding": {"effect": effect, "value": 1.0}}), effect
    # a study without a comparator (one group only) keeps its rates
    for comparator in (None, {"label": ""}, {"label": "None"}, {"label": "(unspecified)"}, {}):
        assert not draft_is_one_group_value({"comparator": comparator,
                                             "finding": {"effect": "incidence rate", "value": 1.0}})
    # a result in words has no number
    assert not draft_is_one_group_value({**with_comparator, "finding": {"effect": "proportion", "value": None}})


def _store(tmp_path):
    (tmp_path / "studies").mkdir()
    (tmp_path / "fulltext").mkdir()
    study = Study(study_id="s_aaa1111111", venue_type=VenueType.peer_reviewed_journal,
                  identifiers={"pmid": "40000001"}, title="GLP-1 and CRC", study_type="primary")
    write_md(study, tmp_path / "studies" / "s_aaa1111111.json", body="the abstract")
    (tmp_path / "fulltext" / "s_aaa1111111.txt").write_text(
        "Full text: adults on sema, HR 0.82 for CRC; renal: n = 128, 0.1%.")


def test_with_the_option_an_unnamed_number_is_dropped_and_counted(tmp_path):
    _store(tmp_path)
    result = run_extract(tmp_path, FakeExtractor([HR, COHORT_SHARE]), fetch=None, numeric_claims_only=True)
    assert result["claims"] == 1
    assert result["claims_with_unnamed_number_dropped"] == 1 and result["claims_without_number_dropped"] == 0
    claim, = [read_md(p) for p in (tmp_path / "claims").glob("c_*.json")]
    assert claim.finding.value == 0.82


def test_with_the_option_a_one_group_value_is_dropped_and_counted(tmp_path):
    _store(tmp_path)
    result = run_extract(tmp_path, FakeExtractor([HR, ONE_GROUP]), fetch=None, numeric_claims_only=True)
    assert result["claims"] == 1
    assert result["claims_with_one_group_value_dropped"] == 1
    assert result["claims_with_unnamed_number_dropped"] == 0


def test_without_the_option_nothing_is_dropped(tmp_path):
    _store(tmp_path)
    result = run_extract(tmp_path, FakeExtractor([HR, COHORT_SHARE, ONE_GROUP]), fetch=None)
    assert result["claims"] == 3 and result["claims_with_unnamed_number_dropped"] == 0
    assert result["claims_with_one_group_value_dropped"] == 0


def test_stores_made_with_the_old_filter_count_as_another_recipe():
    # the filter changed what it keeps, so its part of the signature changed too
    import hashlib
    for tag in (b"numeric-only", b"numeric-only-v2"):
        old = hashlib.sha256(b"abc|claims:" + tag).hexdigest()
        assert claims_signature("abc", numeric_claims_only=True) != old
