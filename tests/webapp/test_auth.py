from fastapi.testclient import TestClient

from living_evidence.webapp.app import create_app
from living_evidence.webapp.auth import AuthStore, hash_password, verify_password


ADMIN_PASSWORD = "correct-horse-battery-staple"


def _app(tmp_path):
    stores = tmp_path / "stores"
    auth_db = tmp_path / "auth.sqlite3"
    app = create_app(str(stores), str(tmp_path / "config.json"),
                     auth_enabled=True, auth_db_path=str(auth_db),
                     auth_cookie_secure=False)
    return TestClient(app), app.state.auth_store


def _admin(store: AuthStore):
    return store.create_user("admin@example.org", "Admin User", ADMIN_PASSWORD,
                             role="admin", must_change_password=False, actor="test")


def _login(client, email="admin@example.org", password=ADMIN_PASSWORD):
    return client.post("/login", data={"email": email, "password": password, "next": "/"},
                       follow_redirects=False)


def test_scrypt_hash_round_trip():
    encoded = hash_password(ADMIN_PASSWORD)
    assert encoded.startswith("scrypt$")
    assert verify_password(encoded, ADMIN_PASSWORD)
    assert not verify_password(encoded, "incorrect password")


def test_auth_gate_login_and_logout(tmp_path):
    client, store = _app(tmp_path)
    _admin(store)
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"].startswith("/login?next=")
    assert client.get("/login").status_code == 200

    response = _login(client)
    assert response.status_code == 303
    assert response.headers["location"] == "/"
    assert "le_session" in response.cookies
    assert client.get("/").status_code == 200

    response = client.post("/logout", follow_redirects=False)
    assert response.status_code == 303
    assert client.get("/", follow_redirects=False).status_code == 303


def test_login_page_has_password_visibility_control(tmp_path):
    client, _ = _app(tmp_path)
    response = client.get("/login")
    assert response.status_code == 200
    assert 'id="show-password"' in response.text
    assert 'aria-controls="password"' in response.text
    assert 'password.type = event.currentTarget.checked ? "text" : "password"' in response.text


def test_admin_creates_reviewer_and_temporary_password_is_shown_once(tmp_path):
    client, store = _app(tmp_path)
    _admin(store)
    _login(client)
    response = client.post("/admin/users", data={
        "name": "Review Person", "email": "reviewer@example.org", "role": "reviewer",
    })
    assert response.status_code == 200
    assert 'href="/">&larr; Back to projects</a>' in response.text
    assert "Temporary password" in response.text
    reviewer = store.get_user_by_email("reviewer@example.org")
    assert reviewer["role"] == "reviewer"
    assert reviewer["must_change_password"]


def test_reviewer_cannot_manage_users(tmp_path):
    client, store = _app(tmp_path)
    store.create_user("reviewer@example.org", "Review Person", ADMIN_PASSWORD,
                      role="reviewer", must_change_password=False, actor="test")
    _login(client, "reviewer@example.org")
    assert client.get("/admin/users").status_code == 403


def test_temporary_account_must_change_password(tmp_path):
    client, store = _app(tmp_path)
    temp = "temp-passphrase-2026"
    store.create_user("reviewer@example.org", "Review Person", temp,
                      role="reviewer", must_change_password=True, actor="test")
    response = _login(client, "reviewer@example.org", temp)
    assert response.headers["location"] == "/account/password"
    assert client.get("/", follow_redirects=False).headers["location"] == "/account/password"
    changed = client.post("/account/password", data={
        "current_password": temp,
        "new_password": "a-new-personal-passphrase",
        "confirm_password": "a-new-personal-passphrase",
    }, follow_redirects=False)
    assert changed.status_code == 303
    assert changed.headers["location"].startswith("/login")
    assert _login(client, "reviewer@example.org", "a-new-personal-passphrase").status_code == 303


def test_disabling_account_ends_live_sessions_and_last_admin_is_protected(tmp_path):
    client, store = _app(tmp_path)
    admin = _admin(store)
    reviewer = store.create_user("reviewer@example.org", "Review Person", ADMIN_PASSWORD,
                                 role="reviewer", must_change_password=False, actor=admin["id"])
    reviewer_client = TestClient(client.app)
    _login(reviewer_client, "reviewer@example.org")
    assert reviewer_client.get("/").status_code == 200
    store.set_user(reviewer["id"], disabled=True, actor=admin["id"])
    assert reviewer_client.get("/", follow_redirects=False).status_code == 303
    try:
        store.set_user(admin["id"], disabled=True, actor=admin["id"])
    except ValueError as exc:
        assert "one active administrator" in str(exc)
    else:
        raise AssertionError("last active administrator was disabled")


def test_cross_site_post_is_refused(tmp_path):
    client, store = _app(tmp_path)
    _admin(store)
    _login(client)
    response = client.post("/logout", headers={"Sec-Fetch-Site": "cross-site"},
                           follow_redirects=False)
    assert response.status_code == 403
