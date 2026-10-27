import json
from pathlib import Path
from living_evidence.tools.mismatch.compute import build_distance_map
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import (
    CanonicalQuestion, QuestionKey, StudySystem, Claim, Facet, Study, VenueType,
)


def _store(tmp_path):
    for d in ("studies", "claims", "canonical_question"):
        (tmp_path / d).mkdir()
    vroot = tmp_path / "vocab"; vroot.mkdir()
    (vroot / "interventions.json").write_text(
        '[{"code":"glp1-ra","label":"g","narrower":["tirzepatide"]},'
        '{"code":"tirzepatide","label":"t","broader":["glp1-ra"]}]', encoding="utf-8")
    for d in ("outcomes", "populations", "comparators"):
        (vroot / f"{d}.json").write_text("[]", encoding="utf-8")
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                     study_type="primary", title="S1"), tmp_path / "studies" / "s_1.json")
    return tmp_path, vroot


def _q(qid, intv):
    return CanonicalQuestion(question_id=qid,
        key=QuestionKey(population="t2d", intervention=intv, comparator="non-user",
                        outcome="MACE", study_system=StudySystem("human")),
        label=qid, status="validated", answered_by=["c_1"])


def test_pairwise_distance(tmp_path):
    store, vroot = _store(tmp_path)
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="i"), outcome=Facet(label="o"),
                     population=Facet(label="p")), store / "claims" / "c_1.json")
    write_node(_q("q_a", "glp1-ra"), store / "canonical_question" / "q_a.json")
    write_node(_q("q_b", "tirzepatide"), store / "canonical_question" / "q_b.json")
    res = build_distance_map(store, vocab_root=vroot)
    assert len(res["pairs"]) == 1
    pair = res["pairs"][0]
    assert pair["axes"]["intervention"] == 0.25     # glp1-ra vs tirzepatide, 1 hop
    assert pair["axes"]["population"] == 0.0
    assert pair["axes"]["study_system"] == 0.0      # both 'primary' -> T3
    # total = mean(0,0.25,0,0,0) over 5 axes
    assert abs(pair["total"] - 0.05) < 1e-9
    assert pair["comparable"] is True


def test_required_unknown_axis_is_incomparable(tmp_path):
    store, vroot = _store(tmp_path)
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="i"), outcome=Facet(label="o"),
                     population=Facet(label="p")), store / "claims" / "c_1.json")
    write_node(_q("q_a", "glp1-ra"), store / "canonical_question" / "q_a.json")
    incomplete = _q("q_b", "tirzepatide").model_copy(update={
        "key": QuestionKey(population="t2d", intervention="tirzepatide",
                           comparator=None, outcome="MACE",
                           study_system=StudySystem("human")),
        "completeness_status": "incomplete",
        "formal_synthesis_eligible": False,
        "formal_synthesis_exclusions": ["canonical:missing_comparator_code"],
    })
    write_node(incomplete, store / "canonical_question" / "q_b.json")

    pair = build_distance_map(store, vocab_root=vroot)["pairs"][0]
    assert pair["axes"]["comparator"] is None
    assert pair["comparable"] is False
    assert pair["total"] is None
    assert pair["incomparability_reasons"] == ["comparator: required axis unknown"]
