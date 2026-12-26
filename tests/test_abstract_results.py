"""Reading the abstract check: the results by study, notes and flags that survive reruns,
and what one study's new findings leave to be rerun."""
import json

import pytest

from living_evidence.tools.dashboard.build import assemble_payload
from living_evidence.tools.fidelity.results import abstract_results
from living_evidence.tools.fidelity.run import run_fidelity
from living_evidence.tools.review.abstract import load_abstract_reviews, record_abstract_review
from living_evidence.tools.review.reviews_io import import_reviews, reviews_path
from living_evidence.tools.schema.cli import main
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import (
    Claim, EstimateAttributes, Facet, Finding, Study, VenueType)
from living_evidence.tools.state.step_status import study_steps_waiting

PAPER = "# T\n\n## Results\n\nThyroid cancer did not differ between groups.\n"


def add_study(store, sid, pmid):
    for name in ("studies", "claims", "fulltext"):
        (store / name).mkdir(parents=True, exist_ok=True)
    write_node(Study(study_id=sid, venue_type=VenueType.peer_reviewed_journal, title=f"Title {sid}",
                     year=2024, identifiers={"pmid": pmid}, body="An abstract.", study_type="primary"),
               store / "studies" / f"{sid}.json")
    add_claim(store, f"c_{sid}", sid)
    (store / "fulltext" / f"{sid}.txt").write_text(PAPER, encoding="utf-8")


def add_claim(store, cid, sid, value=0.8):
    write_node(Claim(claim_id=cid, study_id=sid, frame="PICO", intervention=Facet(label="GLP-1 RA"),
                     comparator=Facet(label="insulin"), outcome=Facet(label="cancer"),
                     population=Facet(label="adults"),
                     finding=Finding(effect="HR", value=value, ci=[0.7, 0.95], quote="HR 0.8"),
                     estimate_attributes=EstimateAttributes(time_frame="5 years", analysis_id="lagged")),
               store / "claims" / f"{cid}.json")


class Judge:
    """Answers by study title; `words` studies state a main result the paper gives in words."""
    def __init__(self, verdicts):
        self.verdicts = verdicts

    def judge(self, title, abstract, claims):
        verdict = self.verdicts[title.split()[-1]]
        first = {"text": f"Main of {title}", "kind": "result", "main": True, "rationale": "why",
                 "verdict": "unsupported" if verdict == "words" else verdict,
                 "mapped_claim_ids": [] if verdict == "words" else [claims[0]["claim_id"]]}
        return {"headline_claims": [
            {"text": "Background", "kind": "other"},
            {"text": "Also fine", "kind": "result", "verdict": "supported",
             "mapped_claim_ids": [claims[0]["claim_id"]]}, first]}

    def locate(self, statements, paper):
        return [{"n": 1, "reported": "words", "quote": "Thyroid cancer did not differ between groups.",
                 "rationale": "in words"}]


@pytest.fixture
def store(tmp_path):
    root = tmp_path / "demo"
    for number, sid in enumerate(("s_1", "s_2", "s_3"), 1):
        add_study(root, sid, str(number))
    run_fidelity(root, Judge({"s_1": "supported", "s_2": "overclaim", "s_3": "words"}))
    return root


def _study(results, sid):
    return next(s for s in results["studies"] if s["study_id"] == sid)


def test_results_put_the_problems_first_with_the_findings_compared(store):
    results = abstract_results(store)
    assert [s["study_id"] for s in results["studies"]] == ["s_2", "s_3", "s_1"]     # worst first
    assert results["counts"] == {"overclaim": 1, "words_only": 1, "supported": 1}
    two = _study(results, "s_2")
    assert two["pmid"] == "2" and [p["text"] for p in two["problems"]] == ["Main of Title s_2"]
    assert [p["text"] for p in two["supported"]] == ["Also fine"]
    assert [p["text"] for p in two["not_results"]] == ["Background"]
    compared = two["problems"][0]["findings"][0]
    assert compared["claim_id"] == "c_s_2" and compared["result"] == "HR 0.8 (0.7 to 0.95)"
    assert compared["time_frame"] == "5 years" and compared["analysis"] == "lagged"
    assert not two["changed"]


def test_studies_whose_main_result_is_only_in_words_are_listed(store):
    words = abstract_results(store)["words_only"]
    assert [(w["study_id"], w["main"]) for w in words] == [("s_3", True)]
    assert words[0]["statements"][0]["paper_quote"] == "Thyroid cancer did not differ between groups."


def test_results_of_an_older_check_can_still_be_read(store):
    path = store / "fidelity" / "map.json"
    path.write_text(json.dumps({"studies": [
        {"study_id": "s_1", "title": "T", "verdict": "unsupported", "headline_claims": [
            {"text": "old", "verdict": "unsupported", "mapped_claim_ids": ["gone"]}]},
        {"study_id": "s_2", "title": "T", "verdict": "unjudged", "headline_claims": []}],
        "counts": {}}), encoding="utf-8")
    results = abstract_results(store)
    assert _study(results, "s_1")["problems"][0]["findings"] == []
    assert _study(results, "s_2")["problems"] == []
    path.unlink()
    assert abstract_results(store)["studies"] == []


def test_a_note_survives_a_rerun_and_says_what_the_verdict_was(store):
    record_abstract_review(store, "s_2", reviewed=True, note="read the paper", now="2026-12-26T10:00:00+00:00")
    run_fidelity(store, Judge({"s_1": "supported", "s_2": "supported", "s_3": "words"}))
    review = _study(abstract_results(store), "s_2")["review"]
    assert review["reviewed"] and review["note"] == "read the paper" and review["verdict"] == "overclaim"
    record_abstract_review(store, "s_2", reviewed=False)
    assert _study(abstract_results(store), "s_2")["review"] is None
    with pytest.raises(ValueError):
        record_abstract_review(store, "s_9", reviewed=True)


def test_notes_leave_other_review_decisions_alone_and_can_be_imported(store, tmp_path):
    path = reviews_path(store, store.name)
    path.parent.mkdir()
    path.write_text(json.dumps({"claims": {"ck_1": {"verdict": "approve"}}}), encoding="utf-8")
    record_abstract_review(store, "s_2", flagged=True, note="overstated")
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["claims"] == {"ck_1": {"verdict": "approve"}} and "pmid:2" in saved["abstract_checks"]
    export = tmp_path / "export.json"
    export.write_text(json.dumps({"abstract_checks": {"pmid:1": {"reviewed": True, "note": "n"}}}),
                      encoding="utf-8")
    import_reviews(store, export, store.name)
    assert set(load_abstract_reviews(store)) == {"pmid:1", "pmid:2"}


def test_only_flagged_studies_are_marked_on_the_dashboard(store):
    record_abstract_review(store, "s_1", reviewed=True, note="fine")
    record_abstract_review(store, "s_2", flagged=True, note="overstated")
    assert assemble_payload(store)["study_flags"] == {
        "s_2": {"verdict": "overclaimed", "note": "overstated"}}
    record_abstract_review(store, "s_2", flagged=False)
    assert assemble_payload(store)["study_flags"] == {}


def test_new_findings_leave_the_later_steps_to_be_rerun_for_that_study(store):
    before = {step["key"] for step in study_steps_waiting(store, "s_1")}
    assert "fidelity" not in before
    add_claim(store, "c_new", "s_1", value=0.5)
    waiting = {step["key"]: step["findings"] for step in study_steps_waiting(store, "s_1")}
    assert waiting["code"] == 2 and waiting["label"] == 2 and "fidelity" in waiting
    assert "synthesize" in waiting
    assert _study(abstract_results(store), "s_1")["changed"]
    assert "fidelity" not in {step["key"] for step in study_steps_waiting(store, "s_2")}


def test_the_commands(store, capsys):
    assert main(["abstract-results", "--store", str(store)]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["counts"]["overclaim"] == 1 and listed["words_only"][0]["study_id"] == "s_3"
    assert main(["abstract-results", "--store", str(store), "--verdict", "overclaim"]) == 0
    assert [s["study_id"] for s in json.loads(capsys.readouterr().out)["studies"]] == ["s_2"]
    assert main(["abstract-review", "s_2", "--store", str(store), "--note", "n", "--flag"]) == 0
    assert json.loads(capsys.readouterr().out)["flagged"] is True
    assert main(["abstract-review", "s_2", "--store", str(store), "--undo"]) == 0
    assert load_abstract_reviews(store) == {}
    capsys.readouterr()
    assert main(["abstract-review", "s_9", "--store", str(store)]) == 1
