"""New step names and the logo in the web app; old addresses still open."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from living_evidence.tools.step_names import NAMES
from living_evidence.webapp.app import create_app
from tests.webapp.conftest import seed_store

SUPPLIED = Path(__file__).parents[2] / "assets" / "logo"
ICONS = ('<link rel="icon" href="/static/logo/favicon.svg" type="image/svg+xml">',
         '<link rel="icon" href="/static/logo/favicon.ico" sizes="any">',
         '<link rel="apple-touch-icon" href="/static/logo/apple-touch-icon.png">')


@pytest.mark.parametrize("key", NAMES)
def test_a_steps_page_keeps_its_address_and_shows_the_new_name(app_client, key):
    client, root, _ = app_client
    seed_store(root / "demo")
    page = client.get(f"/store/demo/step/{key}").text
    name = NAMES[key]
    assert f"<h1>{name.title}</h1><p>{name.description.replace(chr(39), '&#39;')}</p>" in page
    menu = page.split('class="sidebar-nav"')[1].split("</nav>")[0]
    assert all(f"</span>{other.title}</a>" in menu for other in NAMES.values())
    assert not any(f"</span>{old}</a>" in menu for old in ("Fidelity", "Code", "Label", "Synthesize"))


def test_pages_carry_the_logo_and_the_icons(app_client):
    client, root, _ = app_client
    seed_store(root / "demo")
    for address in ("/", "/store/demo"):
        page = client.get(address).text
        assert all(icon in page for icon in ICONS)
        assert '<img' in page and 'src="/static/logo/logo-mark.svg"' in page and ">LE<" not in page


def test_the_logo_files_are_served_as_supplied(app_client):
    client, _, _ = app_client
    for name, kind in (("logo-mark.svg", "image/svg+xml"), ("favicon.svg", "image/svg+xml"),
                       ("favicon.ico", "image/"), ("apple-touch-icon.png", "image/png")):
        got = client.get(f"/static/logo/{name}")
        assert got.status_code == 200 and got.headers["content-type"].startswith(kind)
        assert got.content == (SUPPLIED / name).read_bytes()
    assert client.get("/favicon.ico").content == (SUPPLIED / "favicon.ico").read_bytes()
    assert client.get("/static/logo/../../app.py").status_code == 404


def test_the_sign_in_page_shows_the_logo_before_anyone_signs_in(tmp_path):
    app = create_app(stores_root=str(tmp_path / "stores"), config_path=str(tmp_path / "c.json"),
                     auth_enabled=True, auth_db_path=str(tmp_path / "a.sqlite3"),
                     auth_cookie_secure=False)
    client = TestClient(app, follow_redirects=False)
    page = client.get("/login").text
    assert all(icon in page for icon in ICONS) and 'src="/static/logo/logo-mark.svg"' in page
    assert client.get("/static/logo/logo-mark.svg").status_code == 200
    assert client.get("/favicon.ico").status_code == 200
    assert client.get("/").status_code == 303                       # the rest still needs sign-in
