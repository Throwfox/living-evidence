"""Findings a person adds because the extraction missed them (claims/added.py): each carries
the passage it was read from, and stays when the study is extracted again."""
import json

import pytest

from living_evidence.tools.claims.added import add_finding, added_findings, put_back_added, remove_added
from living_evidence.tools.fidelity.run import load_rows, run_fidelity
from living_evidence.tools.review.reviews_io import import_reviews, reviews_path
from living_evidence.tools.schema.cli import main
from living_evidence.tools.schema.mdio import read_node
from living_evidence.tools.state.step_status import study_steps_waiting
from tests.test_completeness_check import Unused, add_claim, add_study

SENTENCE = "Liver cancer was rarer among users (HR 0.66; 95% CI 0.50-0.88)."
ABSTRACT = "The risk of colon cancer was lower (HR 0.80; 95% CI 0.70-0.95). " + SENTENCE
PAPER = ("# Title s_1\n\n## Abstract\n\nShort.\n\n## Results\n\nThe study was large. In the full text the risk of lung "
         "cancer was lower (HR 0.71; 95% CI 0.60-0.84).\n\n## Discussion\n\nNothing more.\n")
FIELDS = {"passage": SENTENCE, "effect": "HR", "value": 0.66, "low": 0.5, "high": 0.88, "outcome": "liver cancer",
          "intervention": "GLP-1 RA", "comparator": "insulin", "population": "adults"}


@pytest.fixture
def store(tmp_path):
    root = tmp_path / "demo"
    add_study(root, abstract=ABSTRACT, pmid="11", paper=PAPER)
    return root


def _claim(store, claim_id):
    return read_node(store / "claims" / f"{claim_id}.json")


def test_an_added_finding_is_a_normal_finding_with_its_passage(store):
    done = add_finding(store, "s_1", **FIELDS, note="missed", now="2026-12-29T10:00:00+00:00")
    claim = _claim(store, done["claim_id"])
    assert (claim.finding.effect, claim.finding.value, claim.finding.ci) == ("HR", 0.66, [0.5, 0.88])
    assert claim.finding.quote == SENTENCE and claim.added_by_hand.place == "abstract"
    assert claim.added_by_hand.note == "missed" and claim.added_by_hand.at.startswith("2026-12-29")
    span = claim.evidence[0]
    assert (span.field, span.quote, span.section, span.valid) == ("finding", SENTENCE, "Abstract", True)
    assert claim.estimate_attributes.comparison_direction == "GLP-1 RA vs insulin"
    assert claim.provenance.fetched == "abstract" and not claim.needs_review
    assert claim.relevance.method == "human" and claim.content_assessment.disposition == "complete"
    assert claim.review_keys["estimate"] and claim.content_key and claim.claim_family_id
    assert done["claim_id"] in read_node(store / "studies" / "s_1.json").claims


def test_a_passage_from_the_full_text_says_where_it_is(store):
    done = add_finding(store, "s_1", **{**FIELDS, "outcome": "lung cancer", "value": 0.71, "low": 0.6, "high": 0.84,
                       "passage": "the risk of lung cancer  was lower (HR 0.71; 95% CI 0.60–0.84)"})
    claim = _claim(store, done["claim_id"])
    # Kept as it stands in the paper, not as it was typed.
    assert claim.finding.quote == "the risk of lung cancer was lower (HR 0.71; 95% CI 0.60-0.84)"
    assert claim.added_by_hand.place == "full text" and claim.evidence[0].section == "Results"
    assert PAPER[claim.evidence[0].start_char:claim.evidence[0].end_char] == claim.finding.quote


@pytest.mark.parametrize("change, message", [
    ({"passage": ""}, "passage"), ({"passage": "   "}, "passage"), ({"passage": None}, "passage"),
    ({"passage": "HR 0.66"}, "whole sentence"),
    ({"passage": "Liver cancer was much rarer among users (HR 0.66; 95% CI 0.50-0.88)."}, "not in the abstract"),
    ({"value": 0.6}, "does not print 0.6"), ({"high": 0.9}, "does not print 0.9"),
    ({"low": None}, "both ends"), ({"low": 0.88, "high": 0.5}, "between"),
    ({"effect": "P value"}, "measure"), ({"value": None}, "value"), ({"value": -0.66}, "above 0"),
    ({"outcome": " "}, "outcome"), ({"intervention": ""}, "drug"), ({"comparator": ""}, "compared"),
    ({"population": ""}, "population"),
])
def test_what_cannot_be_saved(store, change, message):
    before = sorted(p.name for p in store.rglob("*.json"))
    with pytest.raises(ValueError, match=message):
        add_finding(store, "s_1", **{**FIELDS, **change})
    assert sorted(p.name for p in store.rglob("*.json")) == before


def test_a_result_already_there_is_not_added_twice(store):
    add_finding(store, "s_1", **FIELDS)
    with pytest.raises(ValueError, match="already"):
        add_finding(store, "s_1", **FIELDS)
    with pytest.raises(ValueError, match="already"):
        add_finding(store, "s_1", **{**FIELDS, "outcome": "colon cancer", "value": 0.8, "low": 0.7, "high": 0.95,
                                     "passage": "The risk of colon cancer was lower (HR 0.80; 95% CI 0.70-0.95)."})
    with pytest.raises(ValueError, match="no such study"):
        add_finding(store, "s_9", **FIELDS)


def test_the_check_is_brought_up_to_date_without_a_model(store):
    run_fidelity(store, type("J", (), {"settle": lambda self, *a: None})())
    assert [n["status"] for n in load_rows(store)[0]["numbers"]] == ["matched", "missing"]
    done = add_finding(store, "s_1", **FIELDS)
    assert [n["status"] for n in load_rows(store)[0]["numbers"]] == ["matched", "matched"]
    waiting = {step["key"] for step in study_steps_waiting(store, "s_1")}
    assert "fidelity" not in waiting and {"code", "label", "synthesize"} <= waiting
    remove_added(store, done["claim_id"])
    assert [n["status"] for n in load_rows(store)[0]["numbers"]] == ["matched", "missing"]
    assert added_findings(store) == [] and "c_s_1" in read_node(store / "studies" / "s_1.json").claims


def test_only_an_added_finding_can_be_removed(store):
    with pytest.raises(ValueError, match="added by hand"):
        remove_added(store, "c_s_1")


def test_it_is_recorded_with_the_other_review_decisions_and_can_be_put_back(store, tmp_path):
    path = reviews_path(store, store.name)
    path.parent.mkdir()
    path.write_text(json.dumps({"claims": {"ck_1": {"verdict": "approve"}}}), encoding="utf-8")
    done = add_finding(store, "s_1", **FIELDS)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["claims"] == {"ck_1": {"verdict": "approve"}}
    entry = saved["added_findings"][done["claim_id"]]
    assert entry["study"] == "pmid:11" and entry["passage"] == SENTENCE and entry["place"] == "abstract"
    before = _claim(store, done["claim_id"])
    (store / "claims" / f"{done['claim_id']}.json").unlink()
    assert put_back_added(store) == 1 and _claim(store, done["claim_id"]) == before and put_back_added(store) == 0
    # A colleague's copy of the project gets it with the review decisions.
    other = tmp_path / "other"
    add_study(other, abstract=ABSTRACT, pmid="11", paper=PAPER)
    import_reviews(other, path, "other")
    assert _claim(other, done["claim_id"]).finding == before.finding


def test_details_every_other_finding_agrees_on_are_taken_over(store):
    from living_evidence.tools.schema.mdio import write_node
    from living_evidence.tools.schema.models import RWEMethods
    add_claim(store, "c_2", value=0.5, ci=(0.4, 0.6), outcome="lung cancer")
    for cid, region in (("c_s_1", "Sweden"), ("c_2", "Norway")):
        path = store / "claims" / f"{cid}.json"
        write_node(read_node(path).model_copy(update={"rwe": RWEMethods(
            data_source_name="A registry", data_source_region=region, design_features=["Cohort"])}), path)
    claim = _claim(store, add_finding(store, "s_1", **FIELDS, adjustment="Propensity score matching")["claim_id"])
    assert (claim.rwe.data_source_name, claim.rwe.data_source_region) == ("A registry", None)
    assert claim.rwe.confounding_adjustment_method == "Propensity score matching"
    remove_added(store, claim.claim_id)
    claim = _claim(store, add_finding(store, "s_1", **FIELDS, data_source="Another")["claim_id"])
    assert claim.rwe.data_source_name == "Another"


def test_the_ratio_is_read_in_the_direction_the_person_stated(store):
    from living_evidence.tools.synthesis.direction import stated_orientation
    claim = _claim(store, add_finding(store, "s_1", **FIELDS)["claim_id"])
    assert stated_orientation(claim.estimate_attributes.comparison_direction, claim.intervention.label,
                              claim.comparator.label) == "as_listed"


def test_the_commands(store, capsys):
    out = lambda: json.loads(capsys.readouterr().out)        # noqa: E731
    base = ["added-findings", "add", "s_1", "--store", str(store), "--effect", "HR", "--value", "0.66", "--low", "0.50",
            "--high", "0.88", "--outcome", "liver cancer", "--intervention", "GLP-1 RA", "--comparator", "insulin",
            "--population", "adults"]
    assert main([*base, "--passage", "Not in the paper at all, this sentence (HR 0.66, 0.50, 0.88)."]) == 1
    assert "not in the abstract" in out()["error"]
    with pytest.raises(SystemExit):
        main(base)                                             # the passage is required
    capsys.readouterr()
    assert main([*base, "--passage", SENTENCE]) == 0
    claim_id = out()["claim_id"]
    assert main(["added-findings", "list", "--store", str(store)]) == 0
    listed = out()["findings"]
    assert listed[0]["claim_id"] == claim_id and listed[0]["passage"] == SENTENCE and listed[0]["study_id"] == "s_1"
    assert main(["added-findings", "remove", claim_id, "--store", str(store)]) == 0 and added_findings(store) == []


def test_an_added_finding_is_kept_when_checked_again(store):
    add_finding(store, "s_1", **FIELDS)
    assert run_fidelity(store, Unused())["matched"] == 2
