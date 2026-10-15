from living_evidence.tools.schema.models import Study, VenueType, LifecycleStatus, Provenance
from living_evidence.tools.digest.fetch import digest, segment_sections


def test_digest_uses_abstract_when_no_fulltext():
    s = Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal)
    updated, body = digest(s, abstract="We measured incident CRC.", full_text=None)
    assert updated.provenance.fetched == "abstract"
    assert "incident CRC" in body


def test_digest_prefers_full_text():
    s = Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal)
    updated, body = digest(s, abstract="abs", full_text="Methods\nWe did X.\nResults\nWe found Y.")
    assert updated.provenance.fetched == "full-text"
    assert "We did X." in body


def test_segment_sections_extracts_methods_results():
    text = "Intro blah.\nMethods\nWe enrolled patients.\nResults\nHR was 0.85.\n"
    sections = segment_sections(text)
    assert "enrolled patients" in sections.get("methods", "")
    assert "HR was 0.85" in sections.get("results", "")


def test_digest_handles_no_text():
    s = Study(study_id="s_1", venue_type=VenueType.preprint)
    updated, body = digest(s, abstract=None, full_text=None)
    assert updated.provenance.fetched is None
    assert body == ""


def test_digest_preserves_retrieval_provenance():
    s = Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
              provenance=Provenance(retrieved_at="2026-09-28T00:00:00+00:00",
                                    retrieval_query="glp1 cancer",
                                    retrieval_sources=["pubmed"]))
    updated, _body = digest(s, abstract="abstract")
    assert updated.provenance.fetched == "abstract"
    assert updated.provenance.retrieval_query == "glp1 cancer"
    assert updated.provenance.retrieval_sources == ["pubmed"]
