import json

from fastapi.testclient import TestClient

from living_evidence.tools.demo import build_demo_store
from living_evidence.tools.state.io import load_state
from living_evidence.webapp.app import create_app


def test_full_demo_builds_every_stage_without_external_services(tmp_path):
    store = tmp_path / "demo"
    result = build_demo_store(
        store,
        project_name="Living Evidence Full Demo",
        now="2026-10-27T12:00:00+00:00",
    )

    state = load_state(store)
    assert state.demo_mode is True
    assert all(state.phases[name].status.value == "done" for name in (
        "find", "digest", "judge", "gate", "extract", "normalize",
        "aggregate", "mismatch", "fidelity",
    ))
    assert state.dashboard_protocol_version == state.protocol.version
    assert result["external_requests"] == result["model_calls"] == 0
    assert result["studies"] == 4
    assert result["claims"] == 6
    assert result["questions"] >= 3
    assert (store / "dashboard.html").is_file()
    assert (store / "normalization-completion.json").is_file()
    assert (store / "mismatch" / "map.json").is_file()
    assert (store / "fidelity" / "map.json").is_file()
    manifest = json.loads((store / "demo-manifest.json").read_text(encoding="utf-8"))
    assert manifest["external_requests"] == 0
    assert manifest["model_calls"] == 0
    assert len(state.checkpoints) == 7


def test_full_demo_route_creates_separate_browseable_project(tmp_path):
    stores_root = tmp_path / "stores"
    client = TestClient(create_app(
        stores_root=str(stores_root),
        config_path=str(tmp_path / "config.json"),
        bundles_root=str(tmp_path / "bundles"),
    ))

    response = client.post("/demo", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"].startswith("/store/living-evidence-demo-")
    slug = response.headers["location"].split("/store/", 1)[1].split("?", 1)[0]
    store = stores_root / slug
    assert (store / "dashboard.html").is_file()

    overview = client.get(response.headers["location"])
    assert overview.status_code == 200
    assert "DEMO · SYNTHETIC DATA" in overview.text
    assert "Your evidence dashboard is ready" in overview.text

    dashboard = client.get(f"/store/{slug}/dashboard")
    assert dashboard.status_code == 200
    assert "Open in a new tab" in dashboard.text

    home = client.get("/")
    assert "DEMO · SYNTHETIC" in home.text
