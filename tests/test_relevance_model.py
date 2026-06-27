from living_evidence.tools.schema.models import Study, Relevance, VenueType
from living_evidence.tools.schema.mdio import write_md, read_md
from living_evidence.tools.schema.validator import validate_file


def test_study_relevance_defaults_none():
    s = Study(study_id="s_x", venue_type=VenueType.preprint)
    assert s.relevance is None


def test_study_with_relevance_round_trips(tmp_path):
    studies = tmp_path / "studies"
    studies.mkdir()
    s = Study(study_id="s_ab12", venue_type=VenueType.peer_reviewed_journal,
              relevance=Relevance(relevant=True, confidence=0.9,
                                  reason="on-topic for GLP-1 and cancer",
                                  judged_against="GLP-1 RA AND cancer outcomes"))
    path = studies / "s_ab12.json"
    write_md(s, path)
    back = read_md(path)
    assert back.relevance.relevant is True
    assert back.relevance.confidence == 0.9
    assert back.relevance.judged_against == "GLP-1 RA AND cancer outcomes"
    assert validate_file(path) == []


def test_relevance_relevant_may_be_none_for_unjudged():
    r = Relevance(relevant=None, reason="judge unreachable", judged_against="q")
    assert r.relevant is None
