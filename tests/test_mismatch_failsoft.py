from pathlib import Path
from living_evidence.tools.mismatch.compute import build_distance_map
from living_evidence.tools.mismatch.cluster import build_clusters
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import (
    CanonicalQuestion, QuestionKey, StudySystem, Claim, Facet, Study, VenueType)


def _bare(tmp_path):
    for d in ("studies", "claims", "canonical_question"):
        (tmp_path / d).mkdir()
    vroot = tmp_path / "vocab"; vroot.mkdir()
    for d in ("outcomes", "populations", "comparators", "interventions"):
        (vroot / f"{d}.json").write_text("[]", encoding="utf-8")
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                     study_type="primary", title="S"), tmp_path / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="i"), outcome=Facet(label="o"),
                     population=Facet(label="p")), tmp_path / "claims" / "c_1.json")
    return tmp_path, vroot


def test_uncoded_questions_flag_not_crash(tmp_path):
    store, vroot = _bare(tmp_path)
    for qid in ("q_a", "q_b"):
        write_node(CanonicalQuestion(question_id=qid,
            key=QuestionKey(population=None, intervention=None, comparator=None,
                            outcome=None, study_system=StudySystem("human")),
            label=qid, status="provisional", answered_by=["c_1"]),
            store / "canonical_question" / f"{qid}.json")
    dmap = build_distance_map(store, vocab_root=vroot)
    pair = dmap["pairs"][0]
    assert pair["axes"]["population"] is None
    assert any("uncoded" in f for f in pair["flags"])
    # Study-system remains observable, while missing required axes make the
    # pair formally incomparable.
    assert pair["axes"]["study_system"] == 0.0
    assert pair["total"] is None
    assert pair["comparable"] is False
    clus = build_clusters(store, threshold=0.25, vocab_root=vroot)
    assert clus["clusters"] == []
    assert {row["question_id"] for row in clus["excluded_questions"]} == {
        "q_a", "q_b"}
