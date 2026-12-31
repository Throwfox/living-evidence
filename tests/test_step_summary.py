"""What each step's Simple view says: one line, and what needs a person, by its effect."""
import json

import pytest

from living_evidence.tools.fidelity.run import run_fidelity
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
# c_1 is HR 0.8 (0.6 to 0.95): the abstract of s_1 also prints a result no finding has, and
# that of s_4 prints another interval.
ABSTRACTS = {"s_1": "Risk was lower (HR 0.80; 95% CI 0.60-0.95). In women it was HR 0.61 (95% CI 0.40-0.93).",
             "s_2": "Risk was lower (HR 0.80; 95% CI 0.60-0.95).",
             "s_4": "Breast cancer was rarer (HR 0.80; 95% CI 0.60-0.91). The rate was 7.5 per 1000 person-years. "
                    "Use was associated with a lower risk of death."}


class NoFinding:
    """A model that finds no finding for what it is asked about."""
    def settle(self, title, abstract, numbers, claims):
        return [{"n": n["n"], "is": "result", "claim_ids": []} for n in numbers]


@pytest.fixture
def project(tmp_path):
    s = _Store(tmp_path / "demo")
    save_state(new_state(str(s.root), now="2026-12-01T00:00:00+00:00"), s.root)
    for n in (1, 2, 3, 4):
        s.study(f"s_{n}", body=ABSTRACTS.get(f"s_{n}", ""))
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
    run_fidelity(s.root, NoFinding())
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


def test_results_of_the_abstract_without_a_finding_need_a_look(project):
    """A missing number and another value: nothing else, by how many questions it touches."""
    said = step_summary(project, "extract")
    assert said["headline"].startswith("5 findings from 4 studies.") and said["progress"] is None
    assert said["lines"][0] == "2 of 4 numeric results in the abstracts have a matching finding."
    missed, other = said["attention"]
    assert missed["id"] == "s_1" and missed["effect"] == "In 1 question with several studies" and missed["hint"]
    assert missed["title"] == "Alpha 2025 (PMID 1): 1 result of the abstract has no matching finding"
    assert missed["quote"].startswith("In women it was") and "HR 0.61 (0.40 to 0.93)" in missed["detail"]
    assert [(a["text"], a["do"]) for a in missed["actions"]] == [
        ("Extract this study again…", "redo"), ("Add the finding by hand", "add")]
    assert missed["actions"][0]["step"] == "extract" and missed["actions"][1]["n"] == 2
    assert other["id"] == "s_4" and other["effect"] == "" and [a["text"] for a in other["actions"]] == ["See both values"]
    assert "HR 0.80 (0.60 to 0.91)" in other["detail"] and "HR 0.8 (0.6 to 0.95)" in other["detail"]
    assert "words" not in str(said) and "7.5" not in str(said)              # those are counted in Detailed


def test_what_a_person_reviewed_needs_no_look(project):
    from living_evidence.tools.review.abstract import record_abstract_review
    record_abstract_review(project, "s_1", reviewed=True)
    assert [i["id"] for i in step_summary(project, "extract")["attention"]] == ["s_4"]


def test_findings_that_changed_since_the_check_are_said_in_a_line(project):
    s = _Store.__new__(_Store)
    s.root = project
    s.finding("c_2c", "s_2", value=0.3, ci=(0.2, 0.4), label={})
    said = step_summary(project, "extract")
    assert "The findings of 1 study changed since they were checked against the abstract." in said["lines"]
    assert [i["id"] for i in said["attention"]] == ["s_1", "s_4"]


def test_a_study_with_both_is_one_item(project):
    from living_evidence.tools.schema.mdio import read_node, write_node
    path = project / "studies" / "s_1.json"
    write_node(read_node(path).model_copy(update={
        "body": "Risk was lower (HR 0.80; 95% CI 0.60-0.91). In women it was HR 0.61 (0.40-0.93), in men HR 0.7 (0.5-0.99)."}), path)
    [item] = [i for i in step_summary(project, "extract")["attention"] if i["id"] == "s_1"]
    assert "2 results of the abstract have no matching finding" in item["title"] and "HR 0.61 (0.40 to 0.93) or HR 0.7" in item["detail"]
    assert [a["text"] for a in item["actions"]] == ["Extract this study again…", "Add the finding by hand", "See both values"]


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


def test_the_dashboard_says_how_many_questions_its_index_lists(project, tmp_path, capsys):
    from living_evidence.tools.dashboard.build import build_dashboard
    from tests.dashboard_stores import several_store
    store = several_store(tmp_path)
    save_state(new_state(str(store), now="2026-12-01T00:00:00+00:00"), store)
    build_dashboard(store)
    line = "It shows 4 questions from 6 studies, 3 with several studies; 1 of them about GLP-1 RAs alone, shown first on the dashboard."
    assert line in step_summary(store, "dashboard")["lines"]
    assert main(["summary", "dashboard", "--store", str(store), "--format", "text"]) == 0 and line in capsys.readouterr().out
    # A dashboard of an earlier version has no such list, so no number is given for it.
    (store / "dashboard.html").write_text("<p>older</p>", encoding="utf-8")
    assert not any("with several studies" in said for said in step_summary(store, "dashboard")["lines"])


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
