import json
from pathlib import Path
from living_evidence.tools.canonical.rollup import build_canonical_questions
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import (
    Claim, ClaimRelevance, EvidenceSpan, Facet, Finding, Study, VenueType, Verification,
)


def test_orphan_question_removed(tmp_path):
    (tmp_path / "claims").mkdir(); (tmp_path / "studies").mkdir()
    qdir = tmp_path / "canonical_question"; qdir.mkdir()
    (qdir / "q_orphesphan.json").write_text('{"node_type":"canonical_question","question_id":"q_orphesphan"}')
    orphan = qdir / "q_orphesphan.json"
    write_node(Study(study_id="s_1", title="T", venue_type=VenueType.peer_reviewed_journal, identifiers={"pmid": "1"}),
               tmp_path / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="i", code="i1"),
                     outcome=Facet(label="o", code="o1"),
                     population=Facet(label="p", code="p1"),
                     finding=Finding(effect="HR", value=1.0, quote="HR 1.0"),
                     evidence=[EvidenceSpan(field="finding", quote="HR 1.0",
                                            chunk_id="ch_1", document_sha256="doc",
                                            start_char=0, end_char=6, valid=True)],
                     relevance=ClaimRelevance(disposition="protocol_specific", reason="in scope"),
                     extraction_check=Verification(status="verified", cause="supported"),
                     code_status="validated", content_key="ck_1"),
               tmp_path / "claims" / "c_1.json")
    build_canonical_questions(tmp_path, allow_incomplete=True,
                              override_reason="unit test fixture without normalize stage")
    assert not orphan.exists()                                  # stale q removed
    assert list(qdir.glob("q_*.json"))                          # fresh one written
