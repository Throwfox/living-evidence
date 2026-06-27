from living_evidence.tools.state.ledger import new_state, record_mismatch, PHASES

NOW = "2026-06-18T00:00:00+00:00"


def test_mismatch_phase_recorded():
    assert "mismatch" in PHASES
    s = new_state("store", now=NOW)
    record_mismatch(s, {"pairs": 6, "clusters": 3, "conflicting_clusters": 1}, now=NOW)
    assert s.phases["mismatch"].counts["clusters"] == 3
    assert any(e.kind == "mismatch" for e in s.lineage)
