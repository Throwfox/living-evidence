from living_evidence.tools.state.ledger import new_state, record_aggregate

NOW = "2026-06-18T00:00:00+00:00"


def test_record_aggregate():
    s = new_state("store", now=NOW)
    record_aggregate(s, {"questions": 7, "provisional": 2, "hierarchical": False}, now=NOW)
    assert s.phases["aggregate"].counts["questions"] == 7
    assert any(e.kind == "aggregate" for e in s.lineage)
