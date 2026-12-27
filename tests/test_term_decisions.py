"""What a person decides about a term is used in the question groups and lasts."""
import json

import pytest

from living_evidence.tools.review.terms import FILE, decide_term, read_term_decisions
from living_evidence.tools.schema.cli import main
from living_evidence.tools.synthesis.codes import read_codes, write_codes
from living_evidence.tools.synthesis.profile import load_profile
from living_evidence.tools.synthesis.results import term_results
from living_evidence.tools.synthesis.synthesize import input_fingerprints, run_synthesis
from tests.test_synthesis_run import DPP4, VOCAB, _Store

ARM = "patients without GLP-1 RA therapy"


@pytest.fixture
def project(tmp_path):
    store = _Store(tmp_path)
    store.study("s_1")
    store.finding("c_1", "s_1", comparator=(DPP4, ARM), stated=f"GLP-1 RA vs {ARM}")
    codes = read_codes(tmp_path, "c_1").model_copy(deep=True)
    codes.comparator.concept_ids, codes.comparator.status = [], "uncoded"
    codes.comparator.coder_status = "disagreed"
    write_codes(tmp_path, codes)
    return tmp_path


def _comparators(root):
    return [q["key"]["comparator_class"] for q in run_synthesis(root, load_profile(), VOCAB)["questions"]]


def test_an_arm_the_models_disagreed_about_joins_its_question(project):
    assert _comparators(project) == []
    decide_term(project, "comparator", ARM, "non_use", note="says so in the methods")
    assert _comparators(project) == ["non_use"]
    decide_term(project, "comparator", ARM, "concept", concept_ids=[DPP4], vocabulary=VOCAB)
    assert _comparators(project) != ["non_use"] and len(_comparators(project)) == 1
    decide_term(project, "comparator", ARM, "undo")
    assert _comparators(project) == [] and read_term_decisions(project) == {}


def test_the_models_codes_are_left_as_they_were(project):
    before = (project / "standard_codes" / "c_1.json").read_bytes()
    decide_term(project, "comparator", ARM, "non_use")
    run_synthesis(project, load_profile(), VOCAB)
    assert (project / "standard_codes" / "c_1.json").read_bytes() == before


def test_a_decision_makes_the_question_groups_out_of_date_and_a_note_does_not(project):
    plain = input_fingerprints(project)
    assert "decisions" not in plain                  # earlier question groups stay current
    decide_term(project, "comparator", ARM, "non_use", note="a")
    decided = input_fingerprints(project)
    assert decided["decisions"] and {k: v for k, v in decided.items() if k != "decisions"} == plain
    decide_term(project, "comparator", ARM, "non_use", note="b")
    assert input_fingerprints(project) == decided


def test_a_term_can_be_left_out_on_purpose(project):
    decide_term(project, "comparator", ARM, "leave_out")
    assert _comparators(project) == []
    row = next(r for r in term_results(project)["terms"] if r["label"] == ARM)
    assert not row["coded"] and not row["needs_look"] and row["how"] == "left_out"
    decide_term(project, "outcome", "thyroid cancer", "leave_out")     # any kind of term
    assert "leave_out" in {d["means"] for d in read_term_decisions(project).values()}


def test_the_effect_of_reading_a_term_one_way_or_another(project):
    from living_evidence.tools.synthesis.term_effects import TermEffects
    store = _Store.__new__(_Store)
    store.root = project
    for n in (2, 3):
        store.study(f"s_{n}")
        store.finding(f"c_{n}", f"s_{n}")
    run_synthesis(project, load_profile(), VOCAB)
    effects = TermEffects(project, load_profile(), VOCAB)
    assert effects.could_matter("comparator", ARM)
    assert not effects.could_matter("outcome", "thyroid cancer")               # it has its code
    as_dpp4 = effects.of("comparator", ARM, "concept", [DPP4])
    assert as_dpp4["reading"] == "DPP-4 inhibitors" and len(as_dpp4["joins"]) == 1
    assert "DPP-4 inhibitors" in as_dpp4["joins"][0]
    as_non_use = effects.of("comparator", ARM, "non_use", [])
    assert as_non_use["reading"] == "Non-use" and as_non_use["joins"] == []    # no study answers that yet


def test_the_list_of_terms_says_who_decided(project):
    decide_term(project, "comparator", ARM, "non_use")
    row = next(r for r in term_results(project)["terms"] if r["label"] == ARM)
    assert row["coded"] and not row["needs_look"] and row["how_text"] == "decided by a person"


@pytest.mark.parametrize("facet, label, means, ids", [
    ("comparator", "not a term here", "non_use", []), ("outcome", "thyroid cancer", "non_use", []),
    ("comparator", ARM, "concept", []), ("comparator", ARM, "concept", [999999]), ("comparator", ARM, "nonsense", [])])
def test_a_decision_that_makes_no_sense_is_refused(project, facet, label, means, ids):
    with pytest.raises(ValueError):
        decide_term(project, facet, label, means, concept_ids=ids, vocabulary=VOCAB)
    assert not (project / FILE).exists()


def test_a_damaged_file_stops_the_step_instead_of_dropping_decisions(project):
    (project / "reviews").mkdir()
    (project / FILE).write_text("{", encoding="utf-8")
    with pytest.raises(ValueError, match="term-decisions.json"):
        run_synthesis(project, load_profile(), VOCAB)


def test_the_command(project, capsys):
    assert main(["term-decision", "--store", str(project), "--facet", "comparator", "--term", ARM,
                 "--means", "non_use"]) == 0
    assert json.loads(capsys.readouterr().out)["decision"]["means"] == "non_use"
    assert main(["term-decision", "--store", str(project)]) == 0
    assert len(json.loads(capsys.readouterr().out)["decisions"]) == 1
    assert main(["term-decision", "--store", str(project), "--means", "non_use"]) == 1
