"""What each step's Simple view says: one line, and what needs a person, by its effect."""
import json

import pytest

from living_evidence.tools.review.terms import decide_term
from living_evidence.tools.schema.cli import main
from living_evidence.tools.state.io import save_state
from living_evidence.tools.state.ledger import new_state
from living_evidence.tools.step_summary import STEPS, step_summary
from living_evidence.tools.synthesis.codes import read_codes, write_codes
from living_evidence.tools.synthesis.profile import load_profile
from living_evidence.tools.synthesis.synthesize import run_synthesis
from living_evidence.tools.synthesis.term_effects import TermEffects
from tests.test_synthesis_run import DPP4, VOCAB, _Store

ARM = "DPP-4 users without GLP-1 RA"


@pytest.fixture
def project(tmp_path):
    s = _Store(tmp_path / "demo")
    save_state(new_state(str(s.root), now="2026-12-01T00:00:00+00:00"), s.root)
    for n in (1, 2, 3, 4):
        s.study(f"s_{n}")
    s.finding("c_1", "s_1", label={"analysis_type": "unclear"})
    s.finding("c_2", "s_2", label={})
    s.finding("c_2b", "s_2", value=0.5, label={"analysis_type": "sensitivity"})
    s.finding("c_3", "s_3", comparator=(DPP4, ARM), stated=f"GLP-1 RA vs {ARM}", label={})
    s.finding("c_4", "s_4", comparator=(DPP4, "a <b> group"), outcome=(306,), outcome_label="breast cancer", label={})
    for cid in ("c_3", "c_4"):
        codes = read_codes(s.root, cid).model_copy(deep=True)
        codes.comparator.concept_ids, codes.comparator.status = [], "uncoded"
        codes.comparator.coder_status = "disagreed"
        write_codes(s.root, codes)
    (s.root / "first-authors.json").write_text(json.dumps(
        {"source": "PubMed", "authors": {"1": "Alpha", "2": "Beta", "3": "Gamma"}}))
    (s.root / "fidelity").mkdir()
    (s.root / "fidelity" / "map.json").write_text(json.dumps({"studies": [
        {"study_id": "s_1", "verdict": "caveat_omitted", "headline_claims": []},
        {"study_id": "s_2", "verdict": "supported", "headline_claims": []},
        {"study_id": "s_4", "verdict": "overclaim", "headline_claims": []}]}))
    run_synthesis(s.root, load_profile(), VOCAB)
    return s.root


def _terms(project):
    effects = TermEffects(project, load_profile(), VOCAB)
    readings = lambda rows: [[("concept", [DPP4], "DPP-4 inhibitors"), ("non_use", [], None)]] * len(rows)    # noqa: E731
    return step_summary(project, "code", effects=effects, readings=readings)


def test_terms_say_how_many_have_a_code_and_which_would_add_a_study(project):
    said = _terms(project)
    assert "terms have a standard code" in said["headline"] and 0 < said["progress"] < 1
    [item] = said["attention"]                                    # the other term adds nothing
    assert item["effect"] == "Adds a study to 1 question"
    assert ARM in item["title"] and "Gamma 2025 (PMID 3)" in item["text"]
    assert [a["text"] for a in item["actions"]] == ["DPP-4 inhibitors", "Non-use", "Leave out"]
    assert item["actions"][0] == {"text": "DPP-4 inhibitors", "do": "term", "facet": "comparator", "label": ARM,
                                  "means": "concept", "concept_ids": [DPP4], "title": "DPP-4 inhibitors"}
    assert [r["label"] for r in said["others"]] == ["a <b> group"]


def test_a_decided_term_leaves_the_list_and_can_be_undone(project):
    decide_term(project, "comparator", ARM, "leave_out")
    said = _terms(project)
    assert said["attention"] == [] and [d["label"] for d in said["decided"]] == [ARM]
    assert said["decided"][0]["reading"] == "left without a code"


def test_without_the_vocabulary_the_uncoded_terms_are_still_listed(project):
    said = step_summary(project, "code")
    assert len(said["others"]) == 2 and any("vocabulary index" in line for line in said["lines"])


def test_an_abstract_that_needs_care_comes_by_how_many_questions_it_touches(project):
    said = step_summary(project, "fidelity")
    assert said["headline"].startswith("1 of 3 abstracts")
    assert [i["id"] for i in said["attention"]] == ["s_1", "s_4"]     # s_1 is in a shared question
    assert "1 question" in said["attention"][0]["effect"]
    assert [a["do"] for a in said["attention"][0]["actions"]] == ["abstract", "abstract", "see"]
    from living_evidence.tools.review.abstract import record_abstract_review
    record_abstract_review(project, "s_1", reviewed=True)
    assert [i["id"] for i in step_summary(project, "fidelity")["attention"]] == ["s_4"]


def test_a_check_older_than_the_findings_comes_first_with_its_own_rerun(project, monkeypatch):
    from living_evidence.tools import step_summary as short
    found = short._load(project, "abstract results")
    study = next(s for s in found["studies"] if s["study_id"] == "s_2")
    study["changed"] = True
    said = step_summary(project, "fidelity", get=lambda n: found if n == "abstract results" else short._load(project, n))
    assert said["attention"][0]["id"] == "s_2" and said["attention"][0]["actions"][0]["do"] == "redo"
    assert any("1 check is older" in line for line in said["lines"]) and "**2** to review" in said["lines"][0]


def test_finding_numbers_are_not_shown():
    from living_evidence.tools.step_summary import _short, without_ids
    assert _short("HR 0.63 (c_72962c5aa6/c_fe0737348f) differs; finding c_53292c8beb shows 1.") == "HR 0.63 differs; the finding shows 1."
    assert _short("one two three. four", 15) == "one two three…"
    assert without_ids("Findings c_702bc247a3 and c_c9580395d5 both report HR 0.6.") == "The findings both report HR 0.6."
    assert without_ids("see the finding c_702bc247a3, not c_c9580395d5") == "see the finding, not the finding"
    assert without_ids(None) == "" and without_ids("a c_section") == "a c_section"


def test_only_estimates_that_count_need_a_look(project):
    said = step_summary(project, "label")
    [item] = said["attention"]
    assert "Alpha 2025 (PMID 1)" in item["title"] and "1 main estimate" in item["effect"]


def test_questions_say_what_was_left_out_and_why(project):
    said = step_summary(project, "synthesize")
    assert said["headline"] == "1 question, 1 of them with several studies."
    assert "3 of 5 findings" in " ".join(said["lines"])
    assert any("no standard code" in i["title"] and i["actions"][0]["step"] == "code" for i in said["attention"])


@pytest.mark.parametrize("key", STEPS)
def test_every_step_has_a_summary_and_an_empty_project_has_none_that_fails(project, tmp_path, key):
    said = step_summary(project, key)
    assert said is None or (said["headline"] and isinstance(said["attention"], list))
    empty = tmp_path / "empty"
    empty.mkdir()
    save_state(new_state(str(empty), now="2026-12-01T00:00:00+00:00"), empty)
    step_summary(empty, key)


def test_a_study_without_full_text_is_named(project):
    said = step_summary(project, "fulltext")
    assert said["headline"] == "0 of 4 studies have full text (0%)."
    assert any("Alpha 2025 (PMID 1)" in i["title"] for i in said["attention"])


def test_the_command_prints_it(project, capsys):
    assert main(["summary", "group-by-question", "--store", str(project)]) == 0
    assert json.loads(capsys.readouterr().out)["headline"].startswith("1 question")
    assert main(["summary", "abstract-check", "--store", str(project), "--format", "text"]) == 0
    text = capsys.readouterr().out
    assert "Needs your attention" in text and "**" not in text
