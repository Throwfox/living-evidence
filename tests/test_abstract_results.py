"""Reading the completeness check: the results by study, notes and flags that survive reruns,
and what one study's new findings leave to be rerun."""
import json

import pytest

from living_evidence.tools.fidelity.results import completeness_results, study_flags
from living_evidence.tools.fidelity.run import run_fidelity
from living_evidence.tools.review.abstract import load_abstract_reviews, record_abstract_review
from living_evidence.tools.review.reviews_io import import_reviews, reviews_path
from living_evidence.tools.schema.cli import main
from living_evidence.tools.state.step_status import study_steps_waiting
from tests.test_completeness_check import Unused, add_claim, add_study

MATCHED = "The risk of colon cancer was lower (HR 0.80; 95% CI 0.70-0.95)."
MISSED = MATCHED + " Liver cancer was rarer (HR 0.66; 95% CI 0.50-0.88). Use was associated with a lower risk of death."
CHANGED = "The risk of colon cancer was lower (HR 0.80; 95% CI 0.70-0.91). The rate was 7.5 per 1000 person-years."


class Missing:
    """A model that finds no finding for what it is asked about."""
    def settle(self, title, abstract, numbers, claims):
        return [{"n": n["n"], "is": "result", "claim_ids": [], "note": "No finding is about liver cancer."} for n in numbers]


@pytest.fixture
def store(tmp_path):
    root = tmp_path / "demo"
    for sid, abstract in (("s_1", MATCHED), ("s_2", MISSED), ("s_3", CHANGED)):
        add_study(root, sid, abstract=abstract)
    add_study(root, "s_4", paper=None, claims=False)
    run_fidelity(root, Missing())
    return root


def _study(results, sid):
    return next(s for s in results["studies"] if s["study_id"] == sid)


def test_results_put_missing_numbers_first_with_their_sentence_and_findings(store):
    results = completeness_results(store)
    assert [s["study_id"] for s in results["studies"]] == ["s_2", "s_3", "s_1"]     # s_4 has no full text
    assert {k: results["counts"][k] for k in ("numbers", "matched", "missing", "different", "one_group", "words_only",
                                              "checked", "no_full_text", "to_check")} == {
        "numbers": 4, "matched": 2, "missing": 1, "different": 1, "one_group": 1, "words_only": 1, "checked": 3,
        "no_full_text": 1, "to_check": 0}
    missed = _study(results, "s_2")["missing"][0]
    assert missed["result"] == "HR 0.66 (0.50 to 0.88)" and missed["text"].startswith("Liver cancer was rarer")
    assert missed["note"] == "No finding is about liver cancer." and missed["findings"] == [] and missed["needs_look"]
    other = _study(results, "s_3")["different"][0]
    assert other["result"] == "HR 0.80 (0.70 to 0.91)" and other["findings"][0]["result"] == "HR 0.8 (0.7 to 0.95)"
    assert other["findings"][0]["analysis"] == "lagged" and not _study(results, "s_3")["changed"]


def test_a_study_that_was_never_checked_is_counted_as_to_check(store):
    add_study(store, "s_5", abstract=MATCHED)
    results = completeness_results(store)
    assert results["counts"]["to_check"] == 1 and "s_5" not in {s["study_id"] for s in results["studies"]}
    (store / "fidelity" / "map.json").unlink()
    assert completeness_results(store)["studies"] == []


def test_results_of_an_older_check_show_numbers_and_no_verdicts(store):
    (store / "fidelity" / "matches.json").unlink()
    (store / "fidelity" / "map.json").write_text(json.dumps({"studies": [
        {"study_id": "s_1", "title": "T", "verdict": "unsupported", "headline_claims": [
            {"text": "old", "verdict": "unsupported", "mapped_claim_ids": ["gone"]}]},
        {"study_id": "s_2", "title": "T", "verdict": "overclaim", "headline_claims": []}], "counts": {}}), encoding="utf-8")
    results = completeness_results(store)
    assert _study(results, "s_1")["numbers"][0]["status"] == "matched"
    assert [n["value"] for n in _study(results, "s_2")["missing"]] == ["0.66"]
    assert "verdict" not in _study(results, "s_1") and results["counts"]["to_check"] == 1


def test_a_reviewed_number_stays_reviewed_and_a_new_one_does_not(store):
    record_abstract_review(store, "s_2", reviewed=True, note="a subgroup", now="2026-12-26T10:00:00+00:00")
    run_fidelity(store, Missing())
    study = _study(completeness_results(store), "s_2")
    assert study["review"]["reviewed"] and study["review"]["note"] == "a subgroup"
    assert study["review"]["numbers"] == ["HR 0.66 (0.50 to 0.88)"] and not study["missing"][0]["needs_look"]
    add_study(store, "s_2", abstract=MISSED + " Lung cancer too (HR 0.44; 95% CI 0.30-0.61).")
    run_fidelity(store, Missing())
    assert [n["needs_look"] for n in _study(completeness_results(store), "s_2")["missing"]] == [False, True]
    record_abstract_review(store, "s_2", reviewed=False)
    assert _study(completeness_results(store), "s_2")["review"] is None
    with pytest.raises(ValueError):
        record_abstract_review(store, "s_9", reviewed=True)


def test_a_review_of_an_older_check_hides_no_number(store):
    path = reviews_path(store, store.name)
    path.parent.mkdir()
    path.write_text(json.dumps({"abstract_checks": {"pmid:2": {"reviewed": True, "verdict": "overclaim"}}}), encoding="utf-8")
    assert _study(completeness_results(store), "s_2")["missing"][0]["needs_look"]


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
    assert study_flags(store) == {"s_2": {"note": "overstated"}}
    record_abstract_review(store, "s_2", flagged=False)
    assert study_flags(store) == {}


def test_new_findings_leave_the_later_steps_to_be_rerun_for_that_study(store):
    before = {step["key"] for step in study_steps_waiting(store, "s_1")}
    assert "fidelity" not in before
    add_claim(store, "c_new", "s_1", value=0.5)
    waiting = {step["key"]: step["findings"] for step in study_steps_waiting(store, "s_1")}
    assert waiting["code"] == 2 and waiting["label"] == 2 and "fidelity" in waiting
    assert "synthesize" in waiting
    assert _study(completeness_results(store), "s_1")["changed"]
    assert "fidelity" not in {step["key"] for step in study_steps_waiting(store, "s_2")}


def test_the_commands(store, capsys):
    for command in ("completeness-results", "abstract-results"):               # the older name still works
        assert main([command, "--store", str(store)]) == 0
        assert json.loads(capsys.readouterr().out)["counts"]["missing"] == 1
    assert main(["completeness-results", "--store", str(store), "--status", "different"]) == 0
    assert [s["study_id"] for s in json.loads(capsys.readouterr().out)["studies"]] == ["s_3"]
    assert main(["abstract-review", "s_2", "--store", str(store), "--note", "n", "--flag"]) == 0
    assert json.loads(capsys.readouterr().out)["flagged"] is True
    assert main(["abstract-review", "s_2", "--store", str(store), "--undo"]) == 0
    assert load_abstract_reviews(store) == {}
    capsys.readouterr()
    assert main(["abstract-review", "s_9", "--store", str(store)]) == 1


def test_checking_again_changes_nothing_when_nothing_changed(store):
    before = (store / "fidelity" / "matches.json").read_text()
    run_fidelity(store, Unused(), now="2026-12-29T00:00:00+00:00")
    assert (store / "fidelity" / "matches.json").read_text() == before
