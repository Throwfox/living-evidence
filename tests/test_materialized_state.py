import json

from living_evidence.tools.state.io import load_state
from living_evidence.tools.state.ledger import PhaseStatus, Picos, Protocol
from living_evidence.tools.state.materialized import (
    effective_phase, materialized_facts, reconcile_materialized_state,
)
from tests.webapp.conftest import seed_store


def test_materialized_claims_make_stale_find_and_extract_visible(tmp_path):
    store = tmp_path / "store"
    seed_store(store)
    state = load_state(store)

    facts = materialized_facts(store)

    assert effective_phase(state, store, "find", facts).status == PhaseStatus.done
    assert effective_phase(state, store, "extract", facts).status == PhaseStatus.done


def test_reconcile_repairs_ledger_without_changing_scientific_files(tmp_path):
    store = tmp_path / "store"
    seed_store(store)
    state = load_state(store)
    state.protocol = Protocol(
        research_question="Question", picos=Picos(outcome="Cancer"), scope_string="Scope")
    (store / "normalization-completion.json").write_text(json.dumps({
        "technical_completion": {"passed": True},
        "synthesis_readiness": {"passed": False, "not_ready_claims": 1},
    }), encoding="utf-8")
    (store / "mismatch").mkdir()
    (store / "mismatch" / "map.json").write_text("{}", encoding="utf-8")
    (store / "fidelity").mkdir()
    (store / "fidelity" / "map.json").write_text("{}", encoding="utf-8")
    (store / "dashboard.html").write_text("<html></html>", encoding="utf-8")
    claim_before = (store / "claims" / "c_1.json").read_bytes()

    receipt = reconcile_materialized_state(
        store, state, now="2026-10-27T00:00:00+00:00")

    assert {"find", "extract", "normalize", "aggregate", "mismatch", "fidelity",
            "dashboard"}.issubset(receipt["changed"])
    assert state.phases["extract"].status == PhaseStatus.done
    assert state.phases["extract"].counts["claims"] == 1
    assert state.phases["normalize"].counts["technical_complete"] == 1
    assert state.phases["normalize"].counts["completion_gate_passed"] == 0
    assert state.dashboard_protocol_version == state.protocol.version
    assert state.lineage[-1].kind == "materialized-state-reconciliation"
    assert (store / "claims" / "c_1.json").read_bytes() == claim_before
