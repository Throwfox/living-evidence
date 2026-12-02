"""The setup page: OpenRouter key, citation gate, vocabulary index and profile."""
import json

import pytest

import living_evidence.tools.digest.gate as gate


@pytest.fixture
def gate_ok(monkeypatch):
    monkeypatch.setattr(gate, "preflight_gate", lambda setup: None)


def _config(config_path, **values):
    config_path.write_text(json.dumps(values), encoding="utf-8")


def test_the_key_is_reported_as_set_and_never_shown(app_client, gate_ok):
    client, _, config_path = app_client
    _config(config_path, openrouter_api_key="sk-or-SECRET-123")
    page = client.get("/setup").text
    assert "OpenRouter key" in page and "is set" in page
    assert "SECRET" not in page and "sk-or" not in page


def test_a_missing_key_gets_a_one_line_fix(app_client, gate_ok):
    client, _, config_path = app_client
    _config(config_path)
    page = client.get("/setup").text
    assert "not set" in page and "Add openrouter_api_key to config.json" in page


def test_a_gate_that_cannot_start_shows_its_reason(app_client, monkeypatch):
    client, _, config_path = app_client
    _config(config_path, openrouter_api_key="k")

    def refuse(setup):
        raise gate.GateUnreachable("its environment is missing")

    monkeypatch.setattr(gate, "preflight_gate", refuse)
    page = client.get("/setup").text
    assert "its environment is missing" in page and "./scripts/install.sh" in page


def test_a_missing_index_offers_the_build_button_when_the_download_is_there(app_client, gate_ok,
                                                                              tmp_path):
    client, _, config_path = app_client
    athena = tmp_path / "athena"
    athena.mkdir()
    for name in ("CONCEPT.csv", "CONCEPT_SYNONYM.csv", "CONCEPT_ANCESTOR.csv"):
        (athena / name).write_text("x\n", encoding="utf-8")
    _config(config_path, standard_vocab={"athena_dir": str(athena),
                                         "index_path": str(tmp_path / "idx.sqlite")})
    page = client.get("/setup").text
    assert 'action="/setup/athena/build"' in page and "not built yet" in page


def test_no_download_means_the_fix_is_to_download_it(app_client, gate_ok, tmp_path):
    client, _, config_path = app_client
    _config(config_path, standard_vocab={"athena_dir": str(tmp_path / "none"),
                                         "index_path": str(tmp_path / "idx.sqlite")})
    page = client.get("/setup").text
    assert "Download the Athena vocabularies" in page and "/setup/athena/build" not in page


def test_building_the_index_runs_in_the_background(app_client, gate_ok, tmp_path, monkeypatch):
    import living_evidence.tools.synthesis.athena as athena_module
    client, _, config_path = app_client
    athena = tmp_path / "athena"
    athena.mkdir()
    out = tmp_path / "cache" / "idx.sqlite"
    _config(config_path, standard_vocab={"athena_dir": str(athena), "index_path": str(out)})
    built = []

    def fake_build(source, target, on_progress=None):
        on_progress("concepts kept: 3")
        built.append((str(source), str(target)))
        return {"concepts": 3}

    monkeypatch.setattr(athena_module, "build_index", fake_build)
    response = client.post("/setup/athena/build", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/setup"
    job = client.app.state.jobs.wait("_setup")
    assert job.error is None and built == [(str(athena), str(out))]
    assert "The vocabulary index was built" in client.get("/setup").text


def test_the_default_profile_is_checked(app_client, gate_ok):
    client, _, config_path = app_client
    _config(config_path, synthesis={"profile": "no-such-profile"})
    page = client.get("/setup").text
    assert "no-such-profile" in page and "cannot be read" in page
