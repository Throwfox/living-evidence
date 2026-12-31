"""The dashboard inside the app: its pages, their addresses, what a person can do on them,
and the button that writes the public site."""
import json
import re

import pytest

from tests.dashboard_stores import questions_store, several_store
from tests.webapp.test_project_page import _synthesised


@pytest.fixture
def demo(app_client):
    client, stores_root, _ = app_client
    return client, _synthesised(stores_root)


def _opened(app_client, made):
    """A test project with its dashboard built, opened in the app."""
    from living_evidence.tools.dashboard.build import build_dashboard
    from living_evidence.tools.state.io import save_state
    from living_evidence.tools.state.ledger import new_state
    client, stores_root, _ = app_client
    stores_root.mkdir(exist_ok=True)
    store = made.rename(stores_root / "demo")
    save_state(new_state(str(store), now="2026-12-27T00:00:00+00:00", project_name="GLP-1 and cancer"), store)
    build_dashboard(store)
    return client, store


@pytest.fixture
def questions(app_client, tmp_path):
    """The dashboard's own test project."""
    return _opened(app_client, questions_store(tmp_path / "made"))


def _address(client, words):
    from living_evidence.webapp.routes.dashboard import dashboard_model
    store = next(client.app.state.stores_root.glob("demo"))
    return next(q["slug"] for q in dashboard_model(store)["questions"] if q["slug"].startswith(words))


def test_the_step_leads_to_the_dashboard_and_the_public_site(demo):
    client, _ = demo
    page = client.get("/store/demo/step/dashboard").text
    assert 'href="/store/demo/dashboard"' in page and "Open the dashboard" in page and "<iframe" not in page
    assert "Build public site (free)" in page and "Nothing is put online" in page


def _plain(page):
    return " ".join(re.sub(r"<[^>]+>", " ", re.sub(r"<(script|style)\b.*?</\1>", " ", page, flags=re.S)).split())


def _index_says(client):
    """(questions the index lists at first, those its box "mixed with other drugs" adds)"""
    page = _plain(client.get("/store/demo/dashboard").text)
    first = re.search(r"([\d,]+) questions? with comparable results from several studies", page)
    assert re.search(rf"\b{first[1]} questions? Most studies first", page)            # the list's own heading
    return int(first[1]), int(re.search(r"(\d+) with GLP-1 RAs mixed with other drugs", page)[1])


@pytest.mark.parametrize("view", ["simple", "detailed"])
def test_the_step_gives_the_same_two_numbers_as_the_index(app_client, tmp_path, view):
    client, store = _opened(app_client, several_store(tmp_path / "made", tirzepatide=False))
    page = _plain(client.get(f"/store/demo/step/dashboard?view={view}").text)
    said = re.search(r"(\d+) questions from (\d+) studies, (\d+) with several studies; (\d+) of them about GLP-1 RAs alone, shown first on the dashboard\.", page)
    assert said, page
    first, mixed = _index_says(client)
    assert (int(said[4]), int(said[3])) == (first, first + mixed) == (1, 2)
    assert "of them with several studies" not in page

    # Grouped again but not rebuilt: the step still speaks of the dashboard that opens.
    path = store / "synthesis" / "synthesis.json"
    grouped = json.loads(path.read_text(encoding="utf-8"))
    grouped["questions"], grouped["counts"]["questions"], grouped["counts"]["multi_study_questions"] = [], 0, 0
    path.write_text(json.dumps(grouped), encoding="utf-8")
    assert said[0] in _plain(client.get(f"/store/demo/step/dashboard?view={view}").text) and _index_says(client) == (first, mixed)


@pytest.mark.parametrize("view", ["simple", "detailed"])
def test_one_number_is_enough_when_the_index_shows_them_all(questions, view):
    client, _ = questions
    page = _plain(client.get(f"/store/demo/step/dashboard?view={view}").text)
    assert ", 1 with several studies, shown first on the dashboard." in page and _index_says(client) == (1, 0)


def test_all_findings_gives_the_same_two_numbers_as_the_index(app_client, tmp_path):
    client, _ = _opened(app_client, several_store(tmp_path / "made", tirzepatide=False))
    page = _plain(client.get("/store/demo/dashboard/findings").text)
    said = re.search(r"in (\d+) questions, (\d+) with several studies; (\d+) of them about GLP-1 RAs alone, shown first on the dashboard", page)
    assert said, page
    first, mixed = _index_says(client)
    assert (int(said[3]), int(said[2])) == (first, first + mixed) == (1, 2)


def test_every_page_opens_and_says_it_is_the_internal_view(questions):
    client, _ = questions
    for address in ("", "/about", "/findings", "/q/" + _address(client, "thyroid-cancer-glp-1-ras-vs-dpp-4")):
        got = client.get(f"/store/demo/dashboard{address}")
        assert got.status_code == 200 and "Internal view" in got.text and "noindex" in got.text, address
    for asset in re.findall(r'(?:src|href)="(/dashboard-assets/[^"]+)"', got.text):
        assert client.get(asset).status_code == 200, asset


def test_an_address_with_older_words_leads_to_the_question(questions):
    client, _ = questions
    slug = _address(client, "breast-cancer")
    got = client.get("/store/demo/dashboard/q/older-words-" + slug[-8:], follow_redirects=False)
    assert got.status_code == 307 and got.headers["location"] == f"/store/demo/dashboard/q/{slug}"
    assert client.get("/store/demo/dashboard/q/nothing-0000dead").status_code == 404


def test_the_older_address_still_leads_to_the_dashboard(demo):
    client, _ = demo
    got = client.get("/store/demo/dashboard/view?app=/store/demo", follow_redirects=False)
    assert got.status_code == 307 and got.headers["location"] == "/store/demo/dashboard"


def test_a_reviewers_mark_is_made_on_the_page_and_seen_at_once(questions):
    client, _ = questions
    page = f"/store/demo/dashboard/q/{_address(client, 'thyroid-cancer-glp-1-ras-vs-dpp-4')}"
    form = re.search(r'<form[^>]*action="(/store/demo/studies/s_1/abstract-review)"', client.get(page).text)
    client.post(form.group(1), data={"action": "review", "note": "read <Table 2>"})      # a note, from the study's own list
    done = client.post(form.group(1), data={"action": "flag", "back": page + "#study=1001"}, follow_redirects=False)
    assert done.status_code == 303 and done.headers["location"].startswith(page) and "#study=1001" in done.headers["location"]
    assert "A reviewer flagged this study: read &lt;Table 2&gt;" in client.get(page).text
    # An address outside the project is not followed.
    done = client.post(form.group(1), data={"action": "unflag", "back": "https://evil.example/"}, follow_redirects=False)
    assert "evil" not in done.headers["location"]


def test_what_costs_money_asks_first(questions):
    """Check again and Extract again lead to the page that shows the cost; nothing starts."""
    client, _ = questions
    page = client.get(f"/store/demo/dashboard/q/{_address(client, 'thyroid-cancer-glp-1-ras-vs-dpp-4')}").text
    for step in ("fidelity", "extract"):
        assert f'href="/store/demo/studies/s_1/redo/{step}"' in page
        assert not re.search(rf'<form[^>]*action="[^"]*redo/{step}"', page)


def test_the_page_says_what_changed_since_it_was_built(questions):
    """Asked for after the page is drawn, so the page never waits for it."""
    client, store = questions
    assert client.get("/store/demo/dashboard/notices").json() == []
    assert 'data-src="/store/demo/dashboard/notices"' in client.get("/store/demo/dashboard").text
    path = store / "claims" / "c_main.json"
    claim = json.loads(path.read_text(encoding="utf-8"))
    claim["finding"]["value"] = 0.5
    path.write_text(json.dumps(claim), encoding="utf-8")
    (notice,) = client.get("/store/demo/dashboard/notices").json()
    assert "changed after these questions were grouped" in notice["text"] and notice["link"] == "/store/demo/step/synthesize"


def test_all_findings_holds_what_the_questions_leave_out(questions):
    client, _ = questions
    page = client.get("/store/demo/dashboard/findings").text
    assert "11 findings" in page and "semaglutide" in page
    assert "Women only" in client.get("/store/demo/dashboard/findings?analysis=subgroup").text
    finer = client.get("/store/demo/dashboard/findings?level=class|specific").text
    link = re.search(r'href="([^"]*one=[^"]+)"', finer).group(1).replace("&amp;", "&")
    assert client.get(link).status_code == 200


def test_without_question_groups_the_pages_lead_to_the_step(app_client):
    from living_evidence.tools.state.io import save_state
    from living_evidence.tools.state.ledger import new_state
    client, stores_root, _ = app_client
    store = stores_root / "empty"
    save_state(new_state(str(store), now="2026-12-02T00:00:00+00:00"), store)
    page = client.get("/store/empty/step/dashboard").text
    assert "<iframe" not in page and "No dashboard yet" in page and "Build public site" not in page
    assert client.get("/store/empty/dashboard").status_code == 200


def test_a_dashboard_built_by_an_earlier_version_says_to_rebuild_it(demo):
    client, store = demo
    (store / "dashboard.html").write_text("made by an earlier version", encoding="utf-8")
    got = client.get("/store/demo/dashboard", follow_redirects=False)
    assert got.status_code == 303 and got.headers["location"].startswith("/store/demo/step/dashboard?notice=")
    assert "from an earlier version. Rebuild it" in client.get("/store/demo/step/dashboard").text


def test_the_study_page_lists_the_findings_with_their_quotes(demo):
    client, _ = demo
    page = client.get("/store/demo/studies/s_1").text
    assert "Title of s_1" in page and "PMID" in page
    assert "thyroid cancer" in page and "q" in page            # the finding and its quote
    assert client.get("/store/demo/studies/s_missing").status_code == 404


def test_questions_grouped_by_an_earlier_version_say_to_group_again(demo):
    client, store = demo
    path = store / "synthesis" / "synthesis.json"
    assert "grouped by an earlier version" not in client.get("/store/demo/step/dashboard").text
    data = json.loads(path.read_text(encoding="utf-8"))
    for estimate in data["estimates"].values():
        estimate.pop("source_quote", None)
    path.write_text(json.dumps(data), encoding="utf-8")
    page = client.get("/store/demo/step/dashboard").text
    assert "grouped by an earlier version" in page and "Run Group by question again" in page


# ---- the public site ----

def test_the_public_site_is_written_to_its_folder(questions, tmp_path):
    client, store = questions
    done = client.post("/store/demo/dashboard/public-site", follow_redirects=False)
    assert done.status_code == 303 and done.headers["location"] == "/store/demo/step/dashboard#public-site"
    client.app.state.jobs.wait("demo")
    folder = store.parent.parent / "public-site" / "demo"
    assert (folder / "index.html").is_file() and "Internal view" not in (folder / "index.html").read_text(encoding="utf-8")
    page = client.get("/store/demo/step/dashboard").text
    assert str(folder) in page and "Last built" in page


def test_a_public_site_that_was_refused_says_why(questions, app_client):
    client, store = questions
    app_client[2].write_text(json.dumps({"public_site": {"passage_words": -1}}), encoding="utf-8")
    client.post("/store/demo/dashboard/public-site")
    client.app.state.jobs.wait("demo")
    page = client.get("/store/demo/step/dashboard").text
    assert "the public site was not written" in page.lower() and "whole number" in page
    assert not (store.parent.parent / "public-site").exists()
