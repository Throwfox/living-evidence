import json

from tests.webapp.conftest import seed_store


def test_canonicalize_default_keeps_all_roles(app_client):
    client, stores_root, config_path = app_client
    store = stores_root / "demo"
    seed_store(store)

    r = client.post("/store/demo/canonicalize", data={
        "allow_incomplete": "true", "override_reason": "unit test fixture"})
    assert r.status_code == 200
    state = json.loads((store / "state.json").read_text(encoding="utf-8"))
    cps = [c for c in state["checkpoints"] if c["phase"] == "canonicalize"]
    assert cps[-1]["config"]["roles"] == "all"


def test_canonicalize_roles_filter_records_config(app_client):
    client, stores_root, config_path = app_client
    store = stores_root / "demo"
    seed_store(store)

    r = client.post("/store/demo/canonicalize", data={
        "roles": "primary", "allow_incomplete": "true",
        "override_reason": "unit test fixture"})
    assert r.status_code == 200
    state = json.loads((store / "state.json").read_text(encoding="utf-8"))
    cps = [c for c in state["checkpoints"] if c["phase"] == "canonicalize"]
    assert cps[-1]["config"]["roles"] == "primary"


def test_canonicalize_invalid_role_400s(app_client):
    client, stores_root, config_path = app_client
    store = stores_root / "demo"
    seed_store(store)

    r = client.post("/store/demo/canonicalize", data={"roles": "not-a-real-role"})
    assert r.status_code == 400
