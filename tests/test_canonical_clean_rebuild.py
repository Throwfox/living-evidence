import json
from pathlib import Path
from living_evidence.tools.canonical.rollup import build_canonical_questions
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Claim, Facet, Study, VenueType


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
                     code_status="validated", content_key="ck_1"),
               tmp_path / "claims" / "c_1.json")
    build_canonical_questions(tmp_path)
    assert not orphan.exists()                                  # stale q removed
    assert list(qdir.glob("q_*.json"))                          # fresh one written
