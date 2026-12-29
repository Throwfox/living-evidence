from living_evidence.tools.state.ledger import (
    PHASES, new_state, record_fidelity, PhaseStatus)


def test_fidelity_in_phases_after_extract():
    assert "fidelity" in PHASES
    assert PHASES.index("fidelity") == PHASES.index("extract") + 1


def test_record_fidelity_sets_counts_and_lineage():
    st = new_state("/tmp/store", now="2026-06-18T00:00:00Z")
    record_fidelity(st, {"studies": 5, "checked": 4, "numbers": 9, "matched": 7, "missing": 2,
                         "no_full_text": 1},
                    now="2026-06-18T01:00:00Z")
    ph = st.phases["fidelity"]
    assert ph.status == PhaseStatus.done
    assert ph.counts["missing"] == 2 and ph.counts["no_full_text"] == 1 and ph.counts["different"] == 0
    assert st.lineage[-1].kind == "fidelity"
    assert st.updated == "2026-06-18T01:00:00Z"
