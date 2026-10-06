"""Restore-and-replay: after restoring a phase to a prior version, chain the
downstream stage runners under current settings (mirrors pipeline/refresh.py's
chaining), reusing the same _run_* helpers the individual stage pages call."""
import json

from tests.webapp.conftest import seed_store


def _seed(stores_root, slug="demo"):
    store = stores_root / slug
    seed_store(store)
    return store


def test_restore_offers_downstream_replay(app_client):
    client, stores_root, config_path = app_client
    store = _seed(stores_root)

    client.post("/store/demo/mismatch", data={"threshold": "0.25"})
    client.post("/store/demo/mismatch", data={"threshold": "0.5"})

    r = client.post("/store/demo/checkpoints/restore", data={"phase": "mismatch", "version": "1"},
                    follow_redirects=True)
    assert r.status_code == 200
    assert "Replay downstream from here" in r.text
    assert "fidelity" in r.text and "dashboard" in r.text


def test_replay_runs_downstream_chain_and_reports_each_stage(app_client):
    client, stores_root, config_path = app_client
    store = _seed(stores_root)

    client.post("/store/demo/mismatch", data={"threshold": "0.25"})
    client.post("/store/demo/checkpoints/restore", data={"phase": "mismatch", "version": "1"})

    r = client.post("/store/demo/checkpoints/replay", data={"phase": "mismatch"})
    assert r.status_code == 200
    assert "Replay from mismatch" in r.text
    assert "fidelity" in r.text
    assert "dashboard" in r.text
    assert (store / "dashboard.html").exists()

    state = json.loads((store / "state.json").read_text(encoding="utf-8"))
    fidelity_versions = [c["version"] for c in state["checkpoints"] if c["phase"] == "fidelity"]
    assert fidelity_versions  # fidelity actually ran and got checkpointed as part of the replay


def test_replay_stops_on_first_failure_and_reports_it(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    store = _seed(stores_root)
    client.post("/store/demo/mismatch", data={"threshold": "0.25"})

    import living_evidence.webapp.routes.stages as stages_mod

    def _boom(request, store):
        raise RuntimeError("boom")
    monkeypatch.setattr(stages_mod, "_run_fidelity", _boom)

    r = client.post("/store/demo/checkpoints/replay", data={"phase": "mismatch"})
    assert r.status_code == 200
    assert "error" in r.text
    assert "boom" in r.text
    # dashboard is downstream of fidelity in the chain -- must not have run
    assert not (store / "dashboard.html").exists()


def test_replay_empty_chain_for_dashboard_phase(app_client):
    client, stores_root, config_path = app_client
    _seed(stores_root)
    r = client.post("/store/demo/checkpoints/replay", data={"phase": "dashboard"})
    assert r.status_code == 200
    assert "Replay from dashboard" in r.text
