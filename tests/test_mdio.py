from living_evidence.tools.schema.models import (
    Study, Claim, CanonicalQuestion, Facet, QuestionKey, StudySystem, VenueType,
)
from living_evidence.tools.schema.mdio import write_md, read_md


def test_study_round_trip(tmp_path):
    s = Study(study_id="s_ab12", study_class="observational",
              study_system=StudySystem.human, venue_type=VenueType.peer_reviewed_journal,
              year=2024, claims=["c_ab12"])
    path = tmp_path / "s_ab12.json"
    write_md(s, path)
    loaded = read_md(path)
    assert isinstance(loaded, Study)
    assert loaded == s


def test_claim_round_trip(tmp_path):
    c = Claim(claim_id="c_ab12", study_id="s_ab12", frame="PICO+estimand",
              intervention=Facet(label="semaglutide", code="ATC:A10BJ06"),
              outcome=Facet(label="incident CRC", code="MeSH:D015179", level="clinical"),
              population=Facet(label="T2D adults", code="MeSH:D003924"),
              answers=["q_ab12"])
    path = tmp_path / "c_ab12.json"
    write_md(c, path)
    loaded = read_md(path)
    assert isinstance(loaded, Claim)
    assert loaded == c


def test_question_round_trip(tmp_path):
    q = CanonicalQuestion(question_id="q_ab12",
                          key=QuestionKey(study_system=StudySystem.human,
                                          intervention="ATC:A10BJ06"),
                          label="Semaglutide vs placebo on incident CRC in T2D adults")
    path = tmp_path / "q_ab12.json"
    write_md(q, path)
    loaded = read_md(path)
    assert isinstance(loaded, CanonicalQuestion)
    assert loaded == q


def test_written_file_is_json(tmp_path):
    import json
    q = CanonicalQuestion(question_id="q_ab12",
                          key=QuestionKey(study_system=StudySystem.human),
                          label="x")
    path = tmp_path / "q_ab12.json"
    write_md(q, path)
    data = json.loads(path.read_text(encoding="utf-8"))  # valid JSON
    assert data["node_type"] == "canonical_question"
    assert data["question_id"] == "q_ab12"


def test_study_body_round_trips(tmp_path):
    s = Study(study_id="s_ab12", study_system=StudySystem.human,
              venue_type=VenueType.peer_reviewed_journal)
    path = tmp_path / "s_ab12.json"
    write_md(s, path, body="the abstract text")
    loaded = read_md(path)
    assert loaded.body == "the abstract text"


def test_read_rejects_unknown_node_type(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text('{"node_type": "gibberish"}')
    import pytest
    with pytest.raises(ValueError, match="unknown node_type"):
        read_md(path)
