from pathlib import Path

from living_evidence.tools.schema.models import Study, Claim, CanonicalQuestion
from living_evidence.tools.schema.mdio import read_md, write_md
from living_evidence.tools.schema.validator import validate_file

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def test_examples_parse_to_expected_types():
    study = read_md(EXAMPLES / "s_demo01.json")
    claim = read_md(EXAMPLES / "c_demo01.json")
    question = read_md(EXAMPLES / "q_demo01.json")
    assert isinstance(study, Study)
    assert isinstance(claim, Claim)
    assert isinstance(question, CanonicalQuestion)


def test_claim_links_resolve():
    study = read_md(EXAMPLES / "s_demo01.json")
    claim = read_md(EXAMPLES / "c_demo01.json")
    question = read_md(EXAMPLES / "q_demo01.json")
    assert claim.study_id == study.study_id
    assert claim.claim_id in study.claims
    assert question.question_id in claim.answers
    assert claim.claim_id in question.answered_by


def test_signals_are_null_not_dropped():
    claim = read_md(EXAMPLES / "c_demo01.json")
    assert claim.estimand.intercurrent_event_strategy is None
    assert claim.rob_rating is None
    assert claim.grade_certainty is None
    assert "unstated_intercurrent_event_strategy" in claim.mismatch.flags


def test_hand_authored_re_serialize_round_trip(tmp_path):
    for name in ("s_demo01.json", "c_demo01.json", "q_demo01.json"):
        original = read_md(EXAMPLES / name)
        out = tmp_path / name
        write_md(original, out)
        assert read_md(out) == original


def test_examples_validate_when_placed_in_store_dirs(tmp_path):
    mapping = {"s_demo01.json": "studies", "c_demo01.json": "claims", "q_demo01.json": "questions"}
    for name, folder in mapping.items():
        d = tmp_path / folder
        d.mkdir()
        obj = read_md(EXAMPLES / name)
        dest = d / name
        write_md(obj, dest)
        assert validate_file(dest) == []
