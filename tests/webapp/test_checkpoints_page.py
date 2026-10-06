import json

from tests.webapp.conftest import seed_store
from living_evidence.tools.state.checkpoint import checkpoint_dir


def _seed(stores_root, slug="demo"):
    store = stores_root / slug
    seed_store(store)
    return store


def test_checkpoints_page_lists_versions(app_client):
    client, stores_root, config_path = app_client
    store = _seed(stores_root)

    client.post("/store/demo/mismatch", data={"threshold": "0.25"})
    client.post("/store/demo/mismatch", data={"threshold": "0.5"})

    r = client.get("/store/demo/checkpoints")
    assert r.status_code == 200
    assert "mismatch" in r.text and "v1" in r.text and "v2" in r.text


def test_checkpoint_restore_rolls_back_and_creates_safety_net(app_client):
    client, stores_root, config_path = app_client
    store = _seed(stores_root)

    client.post("/store/demo/mismatch", data={"threshold": "0.25"})
    client.post("/store/demo/mismatch", data={"threshold": "0.5"})

    r = client.post("/store/demo/checkpoints/restore", data={"phase": "mismatch", "version": "1"},
                    follow_redirects=False)
    assert r.status_code == 303

    live_map = json.loads((store / "mismatch" / "map.json").read_text(encoding="utf-8"))
    assert live_map["threshold"] == 0.25
    assert checkpoint_dir(store, "mismatch", 3).is_dir()  # safety-net snapshot of v2 state


def test_checkpoint_restore_missing_version_404s(app_client):
    client, stores_root, config_path = app_client
    _seed(stores_root)
    client.post("/store/demo/mismatch", data={"threshold": "0.25"})

    r = client.post("/store/demo/checkpoints/restore", data={"phase": "mismatch", "version": "9"})
    assert r.status_code == 404


def test_stage_rerun_after_restore_does_not_collide(app_client):
    """Regression: restore rolled back the checkpoint index, so the next run
    reused a version whose directory existed -> 500 FileExistsError."""
    client, stores_root, config_path = app_client
    store = _seed(stores_root)
    client.post("/store/demo/mismatch", data={"threshold": "0.25"})                   # v1
    client.post("/store/demo/mismatch", data={"threshold": "0.5"})                    # v2
    client.post("/store/demo/checkpoints/restore", data={"phase": "mismatch", "version": "1"})  # v3 safety

    r = client.post("/store/demo/mismatch", data={"threshold": "0.75"})
    assert r.status_code == 200
    assert checkpoint_dir(store, "mismatch", 4).is_dir()
    page = client.get("/store/demo/checkpoints").text
    assert all(f"v{n}" in page for n in (1, 2, 3, 4))   # safety net still listed -> undoable


def test_stage_run_heals_store_whose_index_was_already_lost(app_client):
    """Stores broken before the fix: ledger knows v1 but v1-v2 dirs exist."""
    client, stores_root, config_path = app_client
    store = _seed(stores_root)
    client.post("/store/demo/mismatch", data={"threshold": "0.25"})
    client.post("/store/demo/mismatch", data={"threshold": "0.5"})
    state = json.loads((store / "state.json").read_text(encoding="utf-8"))
    state["checkpoints"] = [c for c in state["checkpoints"] if c["version"] == 1]
    (store / "state.json").write_text(json.dumps(state), encoding="utf-8")

    r = client.post("/store/demo/mismatch", data={"threshold": "0.75"})
    assert r.status_code == 200
    assert checkpoint_dir(store, "mismatch", 3).is_dir()
