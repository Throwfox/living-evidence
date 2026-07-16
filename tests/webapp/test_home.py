import json


def test_home_lists_no_stores_initially(app_client):
    client, stores_root, config_path = app_client
    r = client.get("/")
    assert r.status_code == 200
    assert "No stores yet" in r.text


def test_create_store_redirects_and_persists_state(app_client):
    client, stores_root, config_path = app_client
    r = client.post("/stores", data={"slug": "demo", "query": "glp-1 cancer"}, follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/store/demo"
    state = json.loads((stores_root / "demo" / "state.json").read_text(encoding="utf-8"))
    assert state["query"] == "glp-1 cancer"


def test_home_lists_created_store(app_client):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    r = client.get("/")
    assert "demo" in r.text


def test_create_store_twice_does_not_overwrite(app_client):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo", "query": "first"})
    client.post("/stores", data={"slug": "demo", "query": "second"})
    state = json.loads((stores_root / "demo" / "state.json").read_text(encoding="utf-8"))
    assert state["query"] == "first"


def test_overview_404s_for_unknown_store(app_client):
    client, stores_root, config_path = app_client
    r = client.get("/store/nope")
    assert r.status_code == 404
