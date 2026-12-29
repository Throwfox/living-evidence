"""Setup, protocol drafting and the step pages when the models are on another server."""
import io
import json
from urllib.error import HTTPError, URLError

import pytest

import living_evidence.tools.digest.gate as gate
from tests.test_completeness_check import needs_a_model
from tests.test_model_servers import A, B, C, CAMPUS, CHAT, KEY, ONLY_SERVERS, SERVERS, _reply
from tests.webapp.conftest import seed_store


@pytest.fixture
def app(app_client, monkeypatch):
    monkeypatch.setattr(gate, "preflight_gate", lambda setup: None)
    client, stores_root, config_path = app_client
    asked = []

    def serve(cfg, answer=None):
        config_path.write_text(json.dumps(cfg), encoding="utf-8")

        def fetch(url, headers, timeout):
            asked.append((url, headers, timeout))
            reply = answer if answer is not None else json.dumps({"data": [{"id": m} for m in CAMPUS["models"]]}).encode()
            if isinstance(reply, BaseException):
                raise reply
            return reply
        client.app.state.models_fetch = fetch
        return client
    serve.asked, serve.stores_root = asked, stores_root
    return serve


def _row(page, name):
    return page.split(f"<strong>{name}</strong>")[1].split("</tr>")[0]


def test_setup_says_the_openrouter_key_is_not_needed(app):
    page = app(ONLY_SERVERS).get("/setup").text
    row = _row(page, "OpenRouter key")
    assert "not needed" in row and "needs attention" not in row and "Fix:" not in row
    assert "SECRET" not in page


def test_setup_names_the_models_that_still_need_the_key(app):
    cfg = {**ONLY_SERVERS, "fidelity_judge": {"model": "x/other"}}
    row = _row(app(cfg).get("/setup").text, "OpenRouter key")
    assert "needs attention" in row and "x/other" in row and A not in row


def test_setup_asks_each_server_for_its_models(app):
    page = app(ONLY_SERVERS).get("/setup").text
    row = _row(page, "Model server campus")
    assert ">ok<" in row and "SECRET" not in page
    (url, headers, _timeout), = app.asked
    assert url == "https://llm.example.org/v1/models" and headers["Authorization"] == f"Bearer {KEY}"


def test_setup_has_no_server_row_and_asks_nothing_without_the_block(app):
    page = app({"openrouter_api_key": "k"}).get("/setup").text
    assert "Model server" not in page and app.asked == []


@pytest.mark.parametrize("answer, said", [
    (json.dumps({"data": [{"id": A}, {"id": B}]}).encode(), C),
    (HTTPError(CHAT, 401, "Unauthorized", {}, io.BytesIO(b"key sk-campus-SECRET")), "refused the key"),
    (HTTPError(CHAT, 503, "Busy", {}, io.BytesIO(b"")), "503"),
    (URLError("no route"), "does not answer"),
    (ValueError(f"Invalid header value b'Bearer {KEY}'"), "does not answer"),
    (b"<html>", "list of models"),
    (json.dumps({"data": None}).encode(), "list of models"),
])
def test_setup_says_what_is_wrong_with_a_server_and_never_shows_the_key(app, answer, said):
    page = app(ONLY_SERVERS, answer).get("/setup").text
    row = _row(page, "Model server campus")
    assert "needs attention" in row and "Fix:" in row and said in row
    assert "SECRET" not in page


def test_setup_shows_a_wrong_block_with_the_settings_file(app):
    page = app({**SERVERS, "model_servers": {"campus": {**CAMPUS, "base_url": ""}}}).get("/setup").text
    assert "model_servers.campus" in _row(page, "Settings file") and "SECRET" not in page


def test_the_protocol_is_drafted_by_a_model_on_a_server(app, monkeypatch):
    from living_evidence.agent import openrouter_judge
    client = app(ONLY_SERVERS)
    seed_store(app.stores_root / "demo")
    sent = []

    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def urlopen(request, timeout=None):
        sent.append(request.full_url)
        return _Resp(_reply('{"query": "drafted[tiab]"}'))

    monkeypatch.setattr(openrouter_judge.urllib.request, "urlopen", urlopen)
    from living_evidence.webapp.routes import protocol

    class _Request:
        app = client.app
    assert protocol._draft_query(_Request, "q", {"population": "p"}) == "drafted[tiab]" and sent == [CHAT]
    refiner, _ = protocol._refiner(_Request)
    assert refiner is not None


def test_a_step_page_shows_no_price_warning_and_names_the_server(app):
    client = app(ONLY_SERVERS)
    seed_store(app.stores_root / "demo")
    page = client.get("/store/demo/step/fidelity").text
    assert "No price is known" not in page and f"{C} (campus)" in page and "SECRET" not in page


def test_a_wrong_block_does_not_break_the_step_pages(app):
    client = app({**ONLY_SERVERS, "model_servers": {"campus": {**CAMPUS, "models": []}}})
    seed_store(app.stores_root / "demo")
    needs_a_model(app.stores_root / "demo")
    assert client.get("/store/demo/step/fidelity").status_code == 200
    client.post("/store/demo/step/fidelity/run", data={"confirm": "yes"})
    job = client.app.state.jobs.wait("demo")
    assert "model_servers.campus" in job.error
