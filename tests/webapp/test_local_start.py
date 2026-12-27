"""Starting the app locally: one command, the browser opens, sign-in only beyond this computer."""
import socket

import pytest
from fastapi.testclient import TestClient

from living_evidence.webapp import app as app_module
from living_evidence.webapp.app import auth_for_host, create_app, free_port, is_local_host


@pytest.mark.parametrize("host,local", [("127.0.0.1", True), ("localhost", True), ("::1", True),
                                        ("0.0.0.0", False), ("192.168.1.5", False)])
def test_local_hosts_need_no_sign_in_and_others_do(host, local):
    assert is_local_host(host) is local
    assert auth_for_host(host) is (not local)
    assert auth_for_host(host, explicit=True) is True and auth_for_host(host, explicit=False) is False


def test_a_cross_site_post_is_refused_without_sign_in(tmp_path):
    client = TestClient(create_app(stores_root=str(tmp_path / "stores"),
                                   config_path=str(tmp_path / "config.json"), auth_enabled=False))
    for headers in ({"sec-fetch-site": "cross-site"}, {"origin": "https://elsewhere.example"}):
        response = client.post("/stores", data={"slug": "x"}, headers=headers)
        assert response.status_code == 403, headers
    same_site = client.post("/stores", data={"slug": "x"}, headers={"origin": "http://testserver"},
                            follow_redirects=False)
    assert same_site.status_code != 403


def test_a_foreign_host_header_is_refused_when_bound_locally(tmp_path):
    client = TestClient(create_app(stores_root=str(tmp_path / "stores"),
                                   config_path=str(tmp_path / "config.json"),
                                   auth_enabled=False, local_only=True))
    (tmp_path / "stores").mkdir()
    assert client.get("/", headers={"host": "attacker.example"}).status_code == 400
    assert client.get("/", headers={"host": "127.0.0.1:8000"}).status_code == 200
    assert client.get("/", headers={"host": "localhost:8001"}).status_code == 200


def test_the_next_free_port_is_used_when_the_first_is_taken():
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        assert free_port("127.0.0.1", start=port) != port


def test_one_command_starts_it_locally_and_opens_the_browser(tmp_path, monkeypatch):
    started, opened = {}, []
    monkeypatch.setattr("uvicorn.run", lambda app, host, port: started.update(
        app=app, host=host, port=port))
    monkeypatch.setattr(app_module, "_open_browser_later", lambda url: opened.append(url))
    monkeypatch.setattr(app_module, "free_port", lambda host, start=8000: 8123)
    app_module.run(["--stores-root", str(tmp_path / "stores"), "--config", str(tmp_path / "c.json")])
    assert started["host"] == "127.0.0.1" and started["port"] == 8123
    assert started["app"].state.auth_enabled is False
    assert opened == ["http://127.0.0.1:8123/"]


def test_a_networked_start_requires_sign_in_and_does_not_open_a_browser(tmp_path, monkeypatch):
    started, opened = {}, []
    monkeypatch.setattr("uvicorn.run", lambda app, host, port: started.update(app=app, host=host))
    monkeypatch.setattr(app_module, "_open_browser_later", lambda url: opened.append(url))
    app_module.run(["--host", "0.0.0.0", "--port", "8000", "--stores-root", str(tmp_path / "s"),
                    "--config", str(tmp_path / "c.json"), "--auth-db", str(tmp_path / "a.db")])
    assert started["app"].state.auth_enabled is True and opened == []


def test_no_page_can_be_framed_by_another_site(app_client):
    client, _, _ = app_client
    for path in ("/", "/setup"):
        response = client.get(path)
        assert response.headers.get("x-frame-options") == "SAMEORIGIN", path
        assert "frame-ancestors 'self'" in response.headers.get("content-security-policy", ""), path
