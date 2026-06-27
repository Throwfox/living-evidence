from living_evidence.tools.state.ledger import (
    PHASES, new_state, record_fidelity, PhaseStatus)


def test_fidelity_in_phases_after_extract():
    assert "fidelity" in PHASES
    assert PHASES.index("fidelity") == PHASES.index("extract") + 1


def test_record_fidelity_sets_counts_and_lineage():
    st = new_state("/tmp/store", now="2026-06-18T00:00:00Z")
    record_fidelity(st, {"studies": 5, "overclaim": 2, "unsupported": 1,
                         "caveat_omitted": 1, "supported": 1, "unjudged": 0},
                    now="2026-06-18T01:00:00Z")
    ph = st.phases["fidelity"]
    assert ph.status == PhaseStatus.done
    assert ph.counts["overclaim"] == 2
    assert st.lineage[-1].kind == "fidelity"
    assert st.updated == "2026-06-18T01:00:00Z"
