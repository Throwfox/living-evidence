"""Spec §1.1: build_distance_map surfaces a 'provisional code' flag when a facet
axis uses an unvalidated vocab entry. Surfaced-only: must not change distances,
totals, or clustering."""
from living_evidence.tools.mismatch.compute import build_distance_map
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import (
    CanonicalQuestion, QuestionKey, StudySystem, Claim, Facet, Study, VenueType,
)


def _store(tmp_path, intv_status):
    """Two-question store; the interventions vocab has glp1-ra (validated) and
    tirzepatide whose status is parameterized."""
    for d in ("studies", "claims", "canonical_question"):
        (tmp_path / d).mkdir()
    vroot = tmp_path / "vocab"; vroot.mkdir()
    (vroot / "interventions.json").write_text(
        '[{"code":"glp1-ra","label":"g","narrower":["tirzepatide"],'
        '"status":"validated"},'
        '{"code":"tirzepatide","label":"t","broader":["glp1-ra"],'
        f'"status":"{intv_status}"}}]', encoding="utf-8")
    for d in ("outcomes", "populations", "comparators"):
        # both questions share code 't2d'/'MACE'/'non-user' -> need them present + validated
        pass
    (vroot / "populations.json").write_text(
        '[{"code":"t2d","label":"t2d","status":"validated"}]', encoding="utf-8")
    (vroot / "outcomes.json").write_text(
        '[{"code":"MACE","label":"mace","status":"validated"}]', encoding="utf-8")
    (vroot / "comparators.json").write_text(
        '[{"code":"non-user","label":"non-user","status":"validated"}]', encoding="utf-8")
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                     study_type="primary", title="S1"), tmp_path / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="i"), outcome=Facet(label="o"),
                     population=Facet(label="p")), tmp_path / "claims" / "c_1.json")
    return tmp_path, vroot


def _q(qid, intv):
    return CanonicalQuestion(question_id=qid,
        key=QuestionKey(population="t2d", intervention=intv, comparator="non-user",
                        outcome="MACE", study_system=StudySystem("human")),
        label=qid, status="validated", answered_by=["c_1"])


def test_provisional_code_flag_emitted(tmp_path):
    store, vroot = _store(tmp_path, intv_status="provisional")
    write_node(_q("q_a", "glp1-ra"), store / "canonical_question" / "q_a.json")
    write_node(_q("q_b", "tirzepatide"), store / "canonical_question" / "q_b.json")
    res = build_distance_map(store, vocab_root=vroot)
    pair = res["pairs"][0]
    prov = [f for f in pair["flags"] if "provisional" in f]
    assert prov, f"expected a provisional flag, got {pair['flags']}"
    assert any("intervention" in f for f in prov)
    # surfaced-only: distances + total unchanged (tirzepatide is 1 hop from glp1-ra)
    assert pair["axes"]["intervention"] == 0.25
    assert pair["axes"]["population"] == 0.0
    assert pair["axes"]["study_system"] == 0.0
    assert abs(pair["total"] - 0.05) < 1e-9


def test_no_provisional_flag_when_all_validated(tmp_path):
    store, vroot = _store(tmp_path, intv_status="validated")
    write_node(_q("q_a", "glp1-ra"), store / "canonical_question" / "q_a.json")
    write_node(_q("q_b", "tirzepatide"), store / "canonical_question" / "q_b.json")
    res = build_distance_map(store, vocab_root=vroot)
    pair = res["pairs"][0]
    assert not any("provisional" in f for f in pair["flags"]), pair["flags"]
    # distances unchanged regardless
    assert pair["axes"]["intervention"] == 0.25
    assert abs(pair["total"] - 0.05) < 1e-9
