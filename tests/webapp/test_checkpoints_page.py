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
