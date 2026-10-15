"""Stage pages show which checkpoint version is active, list available
versions in a switcher, and switching redirects back to the same page."""
import json

from tests.webapp.conftest import seed_store


def test_mismatch_page_shows_active_version_and_switcher(app_client):
    client, stores_root, config_path = app_client
    store = stores_root / "demo"
    seed_store(store)

    client.post("/store/demo/mismatch", data={"threshold": "0.25"})
    client.post("/store/demo/mismatch", data={"threshold": "0.5"})

    r = client.get("/store/demo/mismatch")
    assert r.status_code == 200
    assert "Data versions in use" in r.text
    assert "v1" in r.text and "v2" in r.text
    assert 'selected>v2' in r.text or 'selected="">v2' in r.text or "v2</option>" in r.text


def test_switching_version_from_stage_page_redirects_back_to_same_page(app_client):
    client, stores_root, config_path = app_client
    store = stores_root / "demo"
    seed_store(store)

    client.post("/store/demo/mismatch", data={"threshold": "0.25"})
    client.post("/store/demo/mismatch", data={"threshold": "0.5"})

    r = client.post("/store/demo/checkpoints/restore",
                    data={"phase": "mismatch", "version": "1", "next": "/store/demo/mismatch"},
                    follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/store/demo/mismatch"

    live_map = json.loads((store / "mismatch" / "map.json").read_text(encoding="utf-8"))
    assert live_map["threshold"] == 0.25

    r = client.get("/store/demo/mismatch")
    assert "Data versions in use" in r.text


def test_extract_page_shows_upstream_find_version(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    store = stores_root / "demo"
    seed_store(store)
    config_path.write_text(json.dumps({"citation_verify_cmd": ["true"]}), encoding="utf-8")

    import living_evidence.tools.sources.pubmed as pm
    import living_evidence.tools.sources.clinicaltrials as ct
    import living_evidence.tools.pipeline.find_digest as fd
    monkeypatch.setattr(pm, "search_pubmed", lambda *a, **k: [])
    monkeypatch.setattr(ct, "search_clinicaltrials", lambda *a, **k: [])
    fake = {"accepted": 0, "queued": 0, "rejected": 0, "flagged": 0, "total": 0, "trials": 0}
    monkeypatch.setattr(fd, "run_find_digest", lambda *a, **k: fake)
    client.post("/store/demo/find", data={"query": "q", "retmax": "5"}, follow_redirects=False)
    client.app.state.jobs.wait("demo")

    r = client.get("/store/demo/extract")
    assert "Find (upstream)" in r.text
    assert "v1" in r.text
