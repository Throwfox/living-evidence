"""The web app reads the same settings, and does not ask for a search a store does not need."""
import json

from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import PhaseState, PhaseStatus, Picos, Protocol
from living_evidence.webapp import pipeline
from tests.webapp.conftest import seed_store


def _extract_stage_import(store):
    seed_store(store)
    state = load_state(store)
    state.protocol = Protocol(research_question="q", picos=Picos(), scope_string="s")
    state.phases["extract"] = PhaseState(status=PhaseStatus.done, counts={"claims": 1},
                                         last_run="2026-12-20T00:00:00+00:00")
    save_state(state, store)
    return state


def test_an_imported_store_with_findings_is_not_sent_back_to_find(tmp_path):
    store = tmp_path / "store"
    state = _extract_stage_import(store)
    statuses = pipeline.step_statuses(store, state)
    assert statuses["find"] == "done" and statuses["extract"] == "done"
    assert "fidelity" not in statuses and statuses["code"] == "to run"
    assert pipeline.next_step(store, state, statuses) != "find"


def test_after_a_protocol_change_find_is_to_run_again(tmp_path):
    store = tmp_path / "store"
    state = _extract_stage_import(store)
    state.protocol_changed_at = "2026-12-21"
    assert pipeline.step_statuses(store, state)["find"] == "to run"


def test_setup_lists_a_setting_nothing_reads(app_client):
    client, _, config = app_client
    config.write_text(json.dumps({"models": {"extract": "a/b"}}))
    page = client.get("/setup").text
    assert "models.extract" in page


def test_a_paid_step_shows_its_settings_before_it_is_confirmed(app_client):
    client, root, config = app_client
    config.write_text(json.dumps({"openrouter_api_key": "sk-secret",
                                  "fidelity_judge": {"model": "x/judge"}}))
    _extract_stage_import(root / "demo")
    page = client.get("/store/demo/step/fidelity").text
    assert "x/judge" in page and "sk-secret" not in page


def test_the_older_extract_page_keeps_only_numeric_findings_when_told_to(app_client, monkeypatch):
    import living_evidence.tools.pipeline.extract_run as extract_run
    client, root, config = app_client
    config.write_text(json.dumps({"openrouter_api_key": "k",
                                  "extract": {"numeric_claims_only": True}}))
    _extract_stage_import(root / "demo")
    seen = {}

    def run_extract(store, extractor, **kw):
        seen.update(kw)
        return {"studies_extracted": 0, "claims": 0}

    monkeypatch.setattr(extract_run, "run_extract", run_extract)
    client.post("/store/demo/extract")
    assert seen["numeric_claims_only"] is True
