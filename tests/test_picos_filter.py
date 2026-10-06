from living_evidence.tools.mismatch.picos_filter import available_picos_values, filter_by_picos
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import (
    CanonicalQuestion, Claim, Facet, QuestionKey, Study, StudySystem, VenueType,
)


def _seed(store):
    for d in ("studies", "claims", "canonical_question"):
        (store / d).mkdir(parents=True)
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                     study_type="primary", title="S1"), store / "studies" / "s_1.json")
    # c_1: GLP-1 RA vs non-user, MACE outcome, t2d population
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     population=Facet(label="Type 2 diabetes", code="t2d"),
                     intervention=Facet(label="GLP-1 receptor agonist", code="glp1-ra"),
                     comparator=Facet(label="Non-user", code="non-user"),
                     outcome=Facet(label="MACE", code="mace")),
               store / "claims" / "c_1.json")
    # c_2: same population/comparator, different intervention/outcome
    write_node(Claim(claim_id="c_2", study_id="s_1", frame="PICO",
                     population=Facet(label="Type 2 diabetes", code="t2d"),
                     intervention=Facet(label="Tirzepatide", code="tirzepatide"),
                     comparator=Facet(label="Non-user", code="non-user"),
                     outcome=Facet(label="All-cause mortality", code="acm")),
               store / "claims" / "c_2.json")

    def q(qid, intervention, outcome, claim_id):
        return CanonicalQuestion(
            question_id=qid,
            key=QuestionKey(population="t2d", intervention=intervention, comparator="non-user",
                            outcome=outcome, study_system=StudySystem("human")),
            label=qid, status="validated", answered_by=[claim_id])
    write_node(q("q_a", "glp1-ra", "mace", "c_1"), store / "canonical_question" / "q_a.json")
    write_node(q("q_b", "tirzepatide", "acm", "c_2"), store / "canonical_question" / "q_b.json")


def test_available_picos_values_lists_distinct_codes_with_labels(tmp_path):
    _seed(tmp_path)
    values = available_picos_values(tmp_path)
    assert {"code": "glp1-ra", "label": "GLP-1 receptor agonist"} in values["intervention"]
    assert {"code": "tirzepatide", "label": "Tirzepatide"} in values["intervention"]
    assert {"code": "mace", "label": "MACE"} in values["outcome"]
    assert {"code": "acm", "label": "All-cause mortality"} in values["outcome"]
    assert values["population"] == [{"code": "t2d", "label": "Type 2 diabetes"}]


def test_available_picos_values_falls_back_to_code_when_no_label_found(tmp_path):
    for d in ("canonical_question",):
        (tmp_path / d).mkdir(parents=True)
    write_node(CanonicalQuestion(question_id="q_a",
        key=QuestionKey(population="orphan-code", intervention=None, comparator=None,
                        outcome=None, study_system=StudySystem("human")),
        label="q_a", status="provisional", answered_by=[]),
        tmp_path / "canonical_question" / "q_a.json")
    values = available_picos_values(tmp_path)
    assert values["population"] == [{"code": "orphan-code", "label": "orphan-code"}]


def test_filter_by_picos_single_component(tmp_path):
    _seed(tmp_path)
    result = filter_by_picos(tmp_path, {"intervention": ["glp1-ra"]})
    assert result["total_questions"] == 1
    assert result["questions"][0]["question_id"] == "q_a"


def test_filter_by_picos_multiple_components_and_together(tmp_path):
    _seed(tmp_path)
    result = filter_by_picos(tmp_path, {"intervention": ["glp1-ra"], "outcome": ["acm"]})
    assert result["total_questions"] == 0  # q_a has outcome=mace, not acm -- AND fails


def test_filter_by_picos_or_within_one_component(tmp_path):
    _seed(tmp_path)
    result = filter_by_picos(tmp_path, {"intervention": ["glp1-ra", "tirzepatide"]})
    assert result["total_questions"] == 2


def test_filter_by_picos_empty_criteria_matches_everything(tmp_path):
    _seed(tmp_path)
    result = filter_by_picos(tmp_path, {})
    assert result["total_questions"] == 2


def test_filter_by_picos_no_canonical_questions_dir(tmp_path):
    result = filter_by_picos(tmp_path, {"outcome": ["mace"]})
    assert result["total_questions"] == 0
    assert result["questions"] == []
