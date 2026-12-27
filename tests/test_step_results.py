"""The saved results of Extract, Standardize terms and Classify estimates, arranged to read."""
import json

import pytest

from living_evidence.agent.saved_answers import SavedAnswers, estimate_answers, term_answers
from living_evidence.agent.concept_coder import ConceptCoder
from living_evidence.agent.estimate_labeler import EstimateLabeler
from living_evidence.agent.json_chat import JsonChat
from living_evidence.tools.extract.results import (
    extract_results, finding_rows, other_place, study_costs, two_values)
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Finding, SourceDisagreement, Study, VenueType
from living_evidence.tools.synthesis.codes import CodedFacet, StandardCodes, write_codes
from living_evidence.tools.synthesis.labels import (
    EstimateLabel, LabelSource, inputs_sha256, label_inputs, write_label)
from living_evidence.tools.synthesis.results import estimate_results, term_results
from tests.test_concept_coder import CANCER, THYROID, _Index
from tests.test_repeats import claim

IMPORTED = "2026-12-26T14:47:45+00:00"


def _study(store, sid, **kw):
    write_node(Study(study_id=sid, venue_type=VenueType.peer_reviewed_journal, title=f"Paper {sid}", year=2025,
                     identifiers={"pmid": sid[2:] * 3}, **kw), store / "studies" / f"{sid}.json")


def _call(store, run, name, trace, *, study=None, path=None, error=None, **extra):
    folder = store / "_audit" / "runs" / run / "calls"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.json").write_text(json.dumps({
        "component": name.split("-")[0], "study_id": study, "error": error, "call_trace": trace,
        "input_reference": {"path": path}, **extra}), encoding="utf-8")


@pytest.fixture
def store(tmp_path):
    store = tmp_path / "demo"
    for name in ("studies", "claims"):
        (store / name).mkdir(parents=True)
    _study(store, "s_1")
    _study(store, "s_2")
    disagree = claim("c_fig", value=0.74)
    disagree.finding.source_disagreement = SourceDisagreement(
        text_value=None, other_value="0.75 (0.37, 0.74)", other_source="Figure 2")
    words = claim("c_words", value=None, ci=None)
    nowhere = claim("c_nowhere", value=3, ci=(2, 4))
    nowhere.evidence = []
    for c in (claim("c_1"), disagree, words, nowhere):
        write_node(c, store / "claims" / f"{c.claim_id}.json")
    return store


def test_a_call_with_retries_is_counted_once(store):
    old, new = "extract-20261219T065027Z-aaaa", "extract-20261226T164147Z-bbbb"
    used = {"usage": {"cost": 1.0}}
    retried = {**used, "attempt_history": [{"usage": {"cost": 0.25}}, used]}
    _call(store, old, "extractor-s_1", [used], study="s_1")
    _call(store, new, "extractor-s_1", [retried, {**used, "checkpoint_reused": True}], study="s_1",
          output={"call_trace": [used]})
    _call(store, new, "verifier-c_1", [used, {"backend": "x"}], path="/x/fulltext/versions/s_1/a.txt")
    _call(store, new, "verifier-c_9", [used])
    costs = study_costs(store, imported_at=IMPORTED)
    assert costs["studies"]["s_1"] == {"here": 2.25, "before": 1.0, "runs": ["2026-12-19", "2026-12-26"]}
    assert costs["here"] == 3.25 and costs["before"] == 1.0
    assert costs["unassigned"] == 1.0 and costs["without_usage"] == 1
    assert study_costs(store, imported_at=None)["before"] == 0


def test_a_run_that_only_reused_saved_work_is_not_another_extraction(store):
    used = {"usage": {"cost": 1.0}}
    _call(store, "extract-20261219T065027Z-a", "extractor-s_1", [used], study="s_1")
    _call(store, "extract-20261219T085027Z-b", "extractor-s_1", [{"checkpoint_reused": True}], study="s_1")
    assert study_costs(store, imported_at=None)["studies"]["s_1"]["runs"] == ["2026-12-19"]


@pytest.mark.parametrize("other, text, expected", [
    ("HR (95% CI): 0.74 (0.37-0.74)", None, "same"), ("0.74", None, "same"),
    ("0.74 (0.37-0.74)", "aHR 0.74 [95% CI .37-.74], p = .027", "same"),
    ("0.74 (0.37, 0.74)", "a lower risk", "same"),
    ("Table 2: GLP-1RA 0.74, SGLT2i 0.80", "0.74 at year 5 (vs. 0.80)", "same"),
    ("p=0.74", "p = .74", "same"), ("0.74 (0.37, 0.75)", "0.37-0.75", "same"), ("0.37", None, "differs"), ("0.7 (0.4, 0.7)", None, "rounding"),
    ("0.75 (0.37, 0.74)", None, "rounding"), ("0.75", "0.74", "rounding"),
    ("HR 0.75 ci=[0.37, 0.74]", "0.74 (0.37-0.74)", "rounding"),
    ("0.76 (0.37, 0.74)", None, "differs"), ("0.80", None, "differs"),
    ("0.74 (0.37, 0.74)", "0.63 (0.46-0.85)", "differs"),
    ("1.4 (0.4, 0.7)", None, "differs"), ("not a number", None, "differs")])
def test_what_the_other_place_prints(other, text, expected):
    """A note that the figure prints the same numbers is not a disagreement."""
    finding = Finding(effect="HR", value=0.74, ci=[0.37, 0.74], quote="q",
                      source_disagreement=SourceDisagreement(text_value=text, other_value=other))
    assert other_place(finding) == expected


def test_extract_results_by_study(store):
    found = extract_results(store)
    first, second = found["studies"]
    assert (first["study_id"], first["findings"], first["with_number"], first["in_words"]) == ("s_1", 4, 3, 1)
    assert (first["disagree"], first["rounding"], first["no_place"]) == (0, 1, 1)
    assert first["pmid"] == "111" and not first["fulltext"] and second["findings"] == 0
    assert found["totals"]["studies"] == 2 and found["totals"]["no_fulltext"] == 2


def test_the_findings_of_a_study_say_where_they_were_read(store):
    rows = {row["claim_id"]: row for row in finding_rows(store, "s_1")}
    assert rows["c_1"]["result"] == "HR 0.52 (0.37 to 0.74)" and rows["c_1"]["place"] == "text, Results"
    assert rows["c_nowhere"]["place"] is None
    assert rows["c_fig"]["disagreement"] == {
        "other": "0.75 (0.37, 0.74)", "text": None, "source": "Figure 2", "quote": None, "kind": "rounding", "note": None}


# --- terms -------------------------------------------------------------------------------

def _codes(store, cid, **facets):
    base = {name: CodedFacet(label=name, status="coded", concept_ids=[1], coder_status="coded")
            for name in ("population", "intervention", "outcome")}
    write_codes(store, StandardCodes(claim_id=cid, study_id="s_1", **{**base, **facets},
                                     coder={"model_a": "m/a", "model_b": "m/b", "judge_model": "m/judge"}))


def _noted(store, cid, value=0.82, text="0.86 (0.80-0.94)", other="0.82 (0.76-0.89)", source="Table 2"):
    c = claim(cid, value=value, ci=(0.76, 0.89), outcome=f"Outcome {cid}")
    c.finding.source_disagreement = SourceDisagreement(text_value=text, other_value=other, other_source=source)
    write_node(c, store / "claims" / f"{cid}.json")
    return c


def test_another_number_is_one_to_check_until_a_person_says_what_it_is(store):
    from living_evidence.tools.claims.repeats_store import decide
    for cid in ("c_two", "c_diff", "c_open"):
        _noted(store, cid)
    decide(store, "c_two", "conflict")
    decide(store, "c_diff", "different", note="another subgroup")
    first = extract_results(store)["studies"][0]
    assert (first["disagree"], first["to_check"]) == (1, 1)
    rows = {row["claim_id"]: row["disagreement"] for row in finding_rows(store, "s_1") if row["disagreement"]}
    assert [rows[c]["kind"] for c in ("c_two", "c_diff", "c_open")] == ["conflict", "different", "differs"]
    assert rows["c_diff"]["note"] == "another subgroup"
    # The value the finding does not use, with where it is printed.
    assert two_values(store) == {"c_two": [{"result": "0.86 (0.80-0.94)", "place": "text"}]}
    decide(store, "c_two", "undo")
    assert two_values(store) == {}


def test_a_decision_is_about_the_numbers_it_was_made_for(store):
    from living_evidence.tools.claims.repeats_store import decide
    _noted(store, "c_two")
    decide(store, "c_two", "different")
    _noted(store, "c_two", text="0.99 (0.90-1.10)")                 # read again, with another number noted
    assert extract_results(store)["studies"][0]["to_check"] == 1


def test_one_row_per_term_with_how_it_was_decided(store):
    rule = CodedFacet(label="MACE", status="coded", composite="mace", source="rule")
    none = CodedFacet(label="others", coder_status="none_fits", concept_type="drug")
    _codes(store, "c_1", outcome=rule)
    _codes(store, "c_fig", outcome=rule, comparator=none)
    _codes(store, "c_nowhere", comparator=CodedFacet(label="either", coder_status="disagreed"))
    (store / "standard_codes" / "c_gone.json").write_text("{}", encoding="utf-8")
    found = term_results(store)
    rows = {(row["facet"], row["label"]): row for row in found["terms"]}
    assert rows["outcome", "MACE"]["findings"] == 2 and rows["outcome", "MACE"]["how"] == "rule"
    assert rows["comparator", "others"]["needs_look"] and not rows["outcome", "MACE"]["needs_look"]
    assert found["counts"] == {"all": 6, "coded": 4, "uncoded": 2, "rule": 1, "disagreed": 1, "look": 2}
    assert found["without_codes"] == 1                    # c_words has no file yet


def test_both_models_answers_come_from_the_saved_ones(tmp_path):
    split = {"core_terms": ["thyroid cancer"], "concept_type": "condition", "note": "a note"}
    replies = {("m/a", "split"): split, ("m/b", "split"): split,
               ("m/a", "pick"): {"concept_ids": [2], "reason": "exact", "confidence": 0.9},
               ("m/b", "pick"): {"concept_ids": [1], "reason": "broader"},
               ("m/judge", "judge"): {"concept_ids": [2], "reason": "names it"}}

    def post(url, headers, body):
        ask = json.loads(body)
        kind = ("judge" if "Two reviewers disagreed" in ask["messages"][0]["content"] else
                "pick" if "CANDIDATES" in ask["messages"][1]["content"] else "split")
        return json.dumps({"choices": [{"message": {"content": json.dumps(replies[ask["model"], kind])}}]}).encode()

    path = tmp_path / "standard-codes.jsonl"
    ConceptCoder(JsonChat("k", post=post, cache_path=path), _Index(), "m/a", "m/b", "m/judge",
                 topic="T").code("outcome", "Thyroid cancer")
    models = {"model_a": "m/a", "model_b": "m/b", "judge_model": "m/judge"}
    found = term_answers(path, _Index(), models, "T", "outcome", "Thyroid cancer")
    assert [a["model"] for a in found["answers"]] == ["m/a", "m/b"]
    assert found["answers"][0] == {"model": "m/a", "terms": ["thyroid cancer"], "note": "a note",
                                   "concept_ids": [2], "reason": "exact", "kind": "condition"}
    assert found["judge"] == {"model": "m/judge", "concept_ids": [2], "reason": "names it"}
    assert found["names"] == {2: THYROID["name"], 1: CANCER["name"]} and found["complete"]
    other = term_answers(path, _Index(), models, "T", "outcome", "Never asked")
    assert other["answers"] == [] and not other["complete"]


def test_saved_answers_never_send_anything(tmp_path):
    reply = SavedAnswers(tmp_path / "none.jsonl").ask("m", "s", "u", "v")
    assert not reply.ok


# --- estimates ---------------------------------------------------------------------------

def _label(store, c, **kw):
    kw.setdefault("source", LabelSource(models=["m/a", "m/b"], agreement="agreed",
                                        prompt_version="estimate-label-v1"))
    write_label(store, EstimateLabel(claim_id=c.claim_id, study_id=c.study_id,
                                     inputs_sha256=inputs_sha256(label_inputs(c)), **kw))


def test_estimates_are_counted_and_the_unsettled_need_a_look(store):
    from living_evidence.tools.schema.mdio import read_node
    c = {cid: read_node(store / "claims" / f"{cid}.json") for cid in ("c_1", "c_fig")}
    _label(store, c["c_1"], analysis_type="main", adjustment="fully_adjusted", orientation="as_listed")
    _label(store, c["c_fig"], analysis_type="subgroup", orientation="unclear")
    found = estimate_results(store)
    rows = {row["claim_id"]: row for row in found["estimates"]}
    assert set(rows) == {"c_1", "c_fig", "c_nowhere"} and found["in_words"] == 1
    assert rows["c_1"]["adjustment"] == "fully adjusted" and not rows["c_1"]["needs_look"]
    assert rows["c_fig"]["needs_look"] == ["direction unclear"]
    assert rows["c_nowhere"]["needs_look"] == ["not classified yet"]
    assert found["counts"]["main"] == 1 and found["counts"]["look"] == 2 and found["counts"]["all"] == 3
    assert rows["c_1"]["pmid"] == "111"


def test_each_models_reason_for_an_estimate(tmp_path):
    c = claim("c_1")
    base = {"analysis_type": "main", "adjustment": "unclear", "population_scope": "whole",
            "author_primary": None, "orientation": "as_listed"}
    replies = {"m/a": {**base, "reason": "says primary"}, "m/b": {**base, "analysis_type": "subgroup",
                                                               "reason": "women only"},
               "m/judge": {**base, "reason": "third"}}

    def post(url, headers, body):
        return json.dumps({"choices": [{"message": {"content": json.dumps(
            replies[json.loads(body)["model"]])}}]}).encode()

    path = tmp_path / "estimate-labels.jsonl"
    EstimateLabeler(JsonChat("k", post=post, cache_path=path), "m/a", "m/b", "m/judge").label(label_inputs(c))
    models = {"model_a": "m/a", "model_b": "m/b", "judge_model": "m/judge"}
    found = estimate_answers(path, models, label_inputs(c))
    assert [(a["model"], a["analysis_type"], a["reason"], a["judge"]) for a in found] == [
        ("m/a", "main", "says primary", False), ("m/b", "subgroup", "women only", False),
        ("m/judge", "main", "third", True)]
    assert estimate_answers(tmp_path / "none.jsonl", models, label_inputs(c)) == []


def test_a_person_can_correct_what_kind_of_analysis_an_estimate_is(store, capsys):
    from living_evidence.tools.schema.cli import main
    from living_evidence.tools.synthesis.labels import read_label
    from living_evidence.tools.synthesis.label_run import label_is_current
    c = claim("c_x", value=0.75, ci=(0.54, 1.04))
    write_node(c, store / "claims" / "c_x.json")
    run = ["reviews", "label", "--store", str(store), "--finding", "c_x"]
    assert main([*run, "--analysis-type", "sensitivity"]) == 1                  # not classified yet
    _label(store, c)
    before = read_label(store, "c_x")
    assert main(run) == 1                                                       # nothing to correct
    capsys.readouterr()
    assert main([*run, "--analysis-type", "sensitivity", "--adjustment", "unadjusted"]) == 0
    after = read_label(store, "c_x")
    assert (after.analysis_type, after.adjustment, after.reviewed) == ("sensitivity", "unadjusted", True)
    assert after.source == before.source and label_is_current(after, c) == label_is_current(before, c)
    assert main(["reviews", "label", "--store", str(store), "--finding", "../c_x", "--analysis-type", "main"]) == 1
