from pathlib import Path
from living_evidence.tools.mismatch.cluster import build_clusters, _components


def test_components_transitive():
    qs = ["a", "b", "c", "d"]
    edges = [("a", "b"), ("b", "c")]   # a-b-c linked; d alone
    comps = _components(qs, edges)
    comps = sorted([sorted(c) for c in comps])
    assert comps == [["a", "b", "c"], ["d"]]


def _setup_two_close(tmp_path):
    # reuse the Task-2 store builder pattern inline
    from living_evidence.tools.schema.mdio import write_node
    from living_evidence.tools.schema.models import (
        CanonicalQuestion, QuestionKey, StudySystem, Claim, Facet, Study, VenueType)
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
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="i"), outcome=Facet(label="o"),
                     population=Facet(label="p")), tmp_path / "claims" / "c_1.json")
    def q(qid, intv):
        return CanonicalQuestion(question_id=qid,
            key=QuestionKey(population="t2d", intervention=intv, comparator="non-user",
                            outcome="MACE", study_system=StudySystem("human")),
            label=qid, status="validated", answered_by=["c_1"])
    write_node(q("q_a", "glp1-ra"), tmp_path / "canonical_question" / "q_a.json")
    write_node(q("q_b", "tirzepatide"), tmp_path / "canonical_question" / "q_b.json")
    return tmp_path, vroot


def test_threshold_merges_close_questions(tmp_path):
    store, vroot = _setup_two_close(tmp_path)
    # total distance between q_a/q_b is 0.05 (only intervention 0.25/5) -> within 0.25
    near = build_clusters(store, threshold=0.25, vocab_root=vroot)
    assert len(near["clusters"]) == 1
    assert sorted(near["clusters"][0]["question_ids"]) == ["q_a", "q_b"]
    # an impossibly tight threshold keeps them separate
    far = build_clusters(store, threshold=0.0, vocab_root=vroot)
    assert len(far["clusters"]) == 2


def _setup_outcome_pair(tmp_path, outcome_a, outcome_b, intv_a="glp1-ra", intv_b="glp1-ra"):
    """Two questions identical except (possibly) outcome and intervention codes.
    The vocab declares a glp1-ra/tirzepatide hierarchy (1-hop) and TWO unrelated
    outcome codes (no broader/narrower link) so an outcome diff is a full 1.0."""
    from living_evidence.tools.schema.mdio import write_node
    from living_evidence.tools.schema.models import (
        CanonicalQuestion, QuestionKey, StudySystem, Claim, Facet, Study, VenueType)
    for d in ("studies", "claims", "canonical_question"):
        (tmp_path / d).mkdir()
    vroot = tmp_path / "vocab"; vroot.mkdir()
    (vroot / "interventions.json").write_text(
        '[{"code":"glp1-ra","label":"g","narrower":["tirzepatide"]},'
        '{"code":"tirzepatide","label":"t","broader":["glp1-ra"]}]', encoding="utf-8")
    # MACE and stroke are unrelated codes (no edge) -> facet distance 1.0
    (vroot / "outcomes.json").write_text(
        '[{"code":"MACE","label":"mace"},{"code":"stroke","label":"stroke"}]', encoding="utf-8")
    for d in ("populations", "comparators"):
        (vroot / f"{d}.json").write_text("[]", encoding="utf-8")
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                     study_type="primary", title="S1"), tmp_path / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="i"), outcome=Facet(label="o"),
                     population=Facet(label="p")), tmp_path / "claims" / "c_1.json")
    def q(qid, intv, outcome):
        return CanonicalQuestion(question_id=qid,
            key=QuestionKey(population="t2d", intervention=intv, comparator="non-user",
                            outcome=outcome, study_system=StudySystem("human")),
            label=qid, status="validated", answered_by=["c_1"])
    write_node(q("q_a", intv_a, outcome_a), tmp_path / "canonical_question" / "q_a.json")
    write_node(q("q_b", intv_b, outcome_b), tmp_path / "canonical_question" / "q_b.json")
    return tmp_path, vroot


def test_outcome_axis_gate_blocks_clustering(tmp_path):
    # identical except a fully-different (unrelated) outcome.
    # axes: pop0,int0,comp0,outcome1.0,ss0 -> total = 1.0/5 = 0.2 <= 0.25,
    # BUT outcome_distance 1.0 > _OUTCOME_CAP (0.25) -> must NOT cluster.
    store, vroot = _setup_outcome_pair(tmp_path, "MACE", "stroke")
    res = build_clusters(store, threshold=0.25, vocab_root=vroot)
    assert len(res["clusters"]) == 2


def test_outcome_axis_gate_allows_1hop_intervention(tmp_path):
    # identical except a 1-hop intervention (outcome same) -> outcome_distance 0.0
    # passes the cap; total small -> clusters together.
    store, vroot = _setup_outcome_pair(tmp_path, "MACE", "MACE",
                                       intv_a="glp1-ra", intv_b="tirzepatide")
    res = build_clusters(store, threshold=0.25, vocab_root=vroot)
    assert len(res["clusters"]) == 1
    assert sorted(res["clusters"][0]["question_ids"]) == ["q_a", "q_b"]


def test_outcome_axis_gate_blocks_uncoded_outcome(tmp_path):
    # The incomplete question is preserved as an explicit clustering exclusion.
    store, vroot = _setup_outcome_pair(tmp_path, "MACE", None)
    res = build_clusters(store, threshold=0.25, vocab_root=vroot)
    assert len(res["clusters"]) == 1
    assert res["clusters"][0]["question_ids"] == ["q_a"]
    assert res["excluded_questions"] == [{
        "question_id": "q_b",
        "reasons": ["canonical:missing_outcome_code"],
        "completeness_status": "incomplete",
        "code_validation_status": "validated",
    }]
