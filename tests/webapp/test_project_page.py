"""The project page and the navigation: the current pipeline in order, budget, profile."""
import json
import re
from pathlib import Path

import pytest

from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import PhaseState, PhaseStatus, Picos, Protocol, new_state
from tests.webapp.conftest import seed_store

NOW = "2026-12-02T00:00:00+00:00"
SHIPPED = (Path(__file__).resolve().parents[2] / "src" / "living_evidence" / "tools" /
           "synthesis" / "profiles" / "diabetes-drugs-cancer.json")


def _synthesised(stores_root):
    from living_evidence.tools.dashboard.build import build_dashboard
    from living_evidence.tools.synthesis.profile import load_profile
    from living_evidence.tools.synthesis.synthesize import run_synthesis
    from tests.test_synthesis_run import VOCAB, _Store
    s = _Store(stores_root / "demo")
    s.study("s_1")
    s.finding("c_1", "s_1", value=0.8, ci=(0.6, 0.95), label={})
    state = new_state(str(s.root), now=NOW, project_name="GLP-1 and cancer")
    state.protocol = Protocol(research_question="Do GLP-1 RAs change cancer risk?",
                              picos=Picos(population="adults"), scope_string="GLP-1 RA and cancer")
    for phase in ("find", "extract"):
        state.phases[phase] = PhaseState(status=PhaseStatus.done, last_run=NOW)
    save_state(state, s.root)
    run_synthesis(s.root, load_profile(), VOCAB)
    build_dashboard(s.root)
    return s.root


@pytest.fixture
def demo(app_client):
    client, stores_root, _ = app_client
    return client, _synthesised(stores_root)


def _nav(html):
    nav = html.split('<nav class="sidebar-nav">', 1)[1].split("</nav>", 1)[0]
    return re.findall(r'href="([^"]+)"', nav)


def test_navigation_follows_the_pipeline_and_drops_the_old_pages(demo):
    client, _ = demo
    links = _nav(client.get("/store/demo/step/label").text)
    assert links == ["/store/demo", "/store/demo/protocol", "/store/demo/step/find",
                     "/store/demo/step/fulltext", "/store/demo/step/extract",
                     "/store/demo/step/fidelity", "/store/demo/step/code",
                     "/store/demo/step/label", "/store/demo/step/synthesize",
                     "/store/demo/step/dashboard", "/store/demo/step/refresh",
                     "/store/demo/saved", "/setup"]
    for old in ("normalize", "canonicalize", "mismatch", "vocabulary", "review"):
        assert not any(link.endswith("/" + old) for link in links), old


def test_the_old_pages_still_open_by_url(app_client):
    client, stores_root, _ = app_client
    seed_store(stores_root / "old")
    for page in ("normalize", "canonicalize", "mismatch"):
        assert client.get(f"/store/old/{page}").status_code == 200, page


def test_the_project_page_shows_statuses_next_step_and_synthesis_currency(demo):
    client, _ = demo
    page = client.get("/store/demo").text
    assert "Do GLP-1 RAs change cancer risk?" in page
    assert 'href="/store/demo/step/fidelity"' in page and "Next step" in page
    assert "Completeness check" in page and "to run" in page and "done" in page
    assert "The question groups are current." in page


def test_an_out_of_date_synthesis_is_said_on_the_project_page(demo):
    client, store = demo
    claim = store / "claims" / "c_1.json"
    data = json.loads(claim.read_text(encoding="utf-8"))
    data["finding"]["value"] = 0.5
    claim.write_text(json.dumps(data), encoding="utf-8")
    assert "The question groups are out of date" in client.get("/store/demo").text


def test_budget_can_be_set_and_cleared_and_spend_is_shown_by_step(demo):
    client, store = demo
    state = load_state(store)
    state.spend_usd = {"code": 1.5, "label": 0.25}
    save_state(state, store)
    response = client.post("/store/demo/budget", data={"budget_usd": "10"}, follow_redirects=False)
    assert response.status_code == 303 and load_state(store).budget_usd == 10
    page = client.get("/store/demo").text
    assert "$1.75 spent of $10.00" in page and "$1.50" in page and "$0.25" in page
    client.post("/store/demo/budget", data={"budget_usd": ""})
    assert load_state(store).budget_usd is None
    refused = client.post("/store/demo/budget", data={"budget_usd": "-3"}, follow_redirects=True)
    assert "not a budget" in refused.text and load_state(store).budget_usd is None


def test_a_shipped_profile_can_be_chosen(demo):
    client, store = demo
    client.post("/store/demo/profile", data={"profile": "diabetes-drugs-fracture"})
    assert load_state(store).synthesis_profile == "diabetes-drugs-fracture"
    assert "Diabetes and obesity drugs and fracture" in client.get("/store/demo").text


def test_an_uploaded_profile_is_validated_and_kept_with_the_project(demo):
    client, store = demo
    profile = json.loads(SHIPPED.read_text(encoding="utf-8"))
    profile["name"] = "my-profile"
    client.post("/store/demo/profile", data={"profile": "upload"},
                files={"profile_file": ("my-profile.json", json.dumps(profile), "application/json")})
    kept = store / "profiles" / "my-profile.json"
    assert kept.is_file() and load_state(store).synthesis_profile == str(kept.resolve())
    assert "my-profile" in client.get("/store/demo").text


def test_an_invalid_profile_file_is_refused_with_its_error(demo):
    client, store = demo
    page = client.post("/store/demo/profile", data={"profile": "upload"},
                       files={"profile_file": ("bad.json", "{not json", "application/json")},
                       follow_redirects=True).text
    assert "could not be used" in page
    assert load_state(store).synthesis_profile is None and not (store / "profiles" / "bad.json").exists()


def test_spend_is_listed_by_step_title_in_pipeline_order(demo):
    client, store = demo
    state = load_state(store)
    state.spend_usd = {"label": 0.14, "code": 0.12, "extract": 8.83, "find": 0.11,
                       "fidelity": 0.2, "refresh": 0.05}
    save_state(state, store)
    page = client.get("/store/demo").text
    table = page.split("Budget and spend", 1)[1].split("</table>", 1)[0]
    names = ["Find &amp; screen", "Extract", "Completeness check", "Standardize terms",
             "Classify estimates", "Refresh"]
    positions = [table.index(f"<td>{name}</td>") for name in names]
    assert positions == sorted(positions)


def _profile_named(name):
    profile = json.loads(SHIPPED.read_text(encoding="utf-8"))
    profile["name"] = name
    return json.dumps(profile)


def test_a_bad_profile_upload_keeps_the_profile_in_use(demo):
    client, store = demo
    client.post("/store/demo/profile", data={"profile": "upload"},
                files={"profile_file": ("my-profile.json", _profile_named("my-profile"),
                                        "application/json")})
    kept = store / "profiles" / "my-profile.json"
    good = kept.read_text(encoding="utf-8")
    page = client.post("/store/demo/profile", data={"profile": "upload"},
                       files={"profile_file": ("my-profile.json", "{broken", "application/json")},
                       follow_redirects=True).text
    assert "could not be used" in page
    assert kept.read_text(encoding="utf-8") == good
    assert load_state(store).synthesis_profile == str(kept.resolve())


def test_an_attached_profile_file_is_used_whatever_the_list_shows(demo):
    client, store = demo
    page = client.post("/store/demo/profile", data={"profile": "diabetes-drugs-fracture"},
                       files={"profile_file": ("mine.json", _profile_named("mine"),
                                               "application/json")},
                       follow_redirects=True).text
    assert load_state(store).synthesis_profile == str((store / "profiles" / "mine.json").resolve())
    assert "from mine.json" in page
