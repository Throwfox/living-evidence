import json

from tests.webapp.conftest import seed_store
from living_evidence.tools.state.checkpoint import checkpoint_dir
from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import PhaseState, PhaseStatus
from living_evidence.webapp.routes.checkpoints import _create_full_checkpoint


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


def test_create_full_checkpoint_freezes_current_store(app_client):
    client, stores_root, config_path = app_client
    store = _seed(stores_root)
    client.post("/store/demo/mismatch", data={"threshold": "0.25"})
    sentinel = store / "current-handoff.txt"
    sentinel.write_text("current", encoding="utf-8")

    page = client.get("/store/demo/checkpoints")
    assert page.status_code == 200
    assert "Create a full checkpoint" in page.text
    assert "Compare evidence" in page.text

    response = client.post(
        "/store/demo/checkpoints/create-full",
        data={"reason": "team acceptance"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert "created_phase=mismatch" in response.headers["location"]
    assert "created_version=2" in response.headers["location"]

    snapshot = checkpoint_dir(store, "mismatch", 2)
    assert (snapshot / "current-handoff.txt").read_text(encoding="utf-8") == "current"
    assert not (snapshot / "_checkpoints").exists()

    state = json.loads((store / "state.json").read_text(encoding="utf-8"))
    checkpoint = next(
        item for item in state["checkpoints"]
        if item["phase"] == "mismatch" and item["version"] == 2
    )
    assert checkpoint["config"]["reason"] == "team acceptance"
    assert checkpoint["config"]["kind"] == "full-store-freeze"
    assert state["active_checkpoints"]["mismatch"] == 2


def test_create_full_checkpoint_service_freezes_current_store(tmp_path):
    store = tmp_path / "service-store"
    seed_store(store)
    (store / "mismatch").mkdir()
    (store / "mismatch" / "map.json").write_text("{}", encoding="utf-8")
    seeded_state = load_state(store)
    seeded_state.phases["mismatch"] = PhaseState(status=PhaseStatus.done)
    save_state(seeded_state, store)
    sentinel = store / "current-handoff.txt"
    sentinel.write_text("current", encoding="utf-8")

    phase, version = _create_full_checkpoint(store, "service acceptance")

    assert phase == "mismatch"
    snapshot = checkpoint_dir(store, phase, version)
    assert (snapshot / "current-handoff.txt").read_text(encoding="utf-8") == "current"
    assert not (snapshot / "_checkpoints").exists()
    state = json.loads((store / "state.json").read_text(encoding="utf-8"))
    checkpoint = next(
        item for item in state["checkpoints"]
        if item["phase"] == phase and item["version"] == version
    )
    assert checkpoint["config"]["reason"] == "service acceptance"
    assert checkpoint["config"]["kind"] == "full-store-freeze"
    assert state["active_checkpoints"][phase] == version


def test_a_dashboard_checkpoint_can_be_created_and_exported_from_the_page(app_client):
    from tests.webapp.test_project_page import _synthesised
    client, stores_root, _ = app_client
    store = _synthesised(stores_root)
    page = client.get("/store/demo/checkpoints").text
    assert 'action="/store/demo/checkpoints/create-dashboard"' in page
    response = client.post("/store/demo/checkpoints/create-dashboard", follow_redirects=False)
    assert response.status_code == 303
    assert "created_phase=dashboard&created_version=1" in response.headers["location"]
    assert (store / "_checkpoints" / "dashboard" / "v1" / "synthesis" / "synthesis.json").is_file()
    assert "dashboard v1" in client.get("/store/demo/checkpoints/export").text


def test_a_dashboard_checkpoint_without_a_synthesis_is_refused_with_the_reason(app_client):
    from living_evidence.tools.state.io import save_state
    from living_evidence.tools.state.ledger import new_state
    client, stores_root, _ = app_client
    store = stores_root / "plain"
    save_state(new_state(str(store), now="2026-12-02T00:00:00+00:00"), store)
    page = client.post("/store/plain/checkpoints/create-dashboard", follow_redirects=True).text
    assert "run `group-by-question`" in page and not (store / "_checkpoints" / "dashboard").exists()
