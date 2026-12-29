"""The public, read-only copy of the app (--demo): what it refuses, what it shows, and what
it must never show."""
import csv
import io
import json
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from living_evidence.tools.claims.added import add_finding
from living_evidence.tools.dashboard.build import build_dashboard
from living_evidence.tools.fidelity.run import run_fidelity
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import EvidenceSpan
from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import Picos, Protocol
from living_evidence.tools.synthesis.profile import load_profile
from living_evidence.tools.synthesis.synthesize import run_synthesis
from living_evidence.webapp import demo
from living_evidence.webapp.app import create_app
from living_evidence.webapp.pipeline import STEPS
from tests.test_step_summary import project as _project          # noqa: F401
from tests.test_synthesis_run import VOCAB

KEY = "sk-or-v1-0123456789abcdef0123"
ID = {"slug": "demo", "study_id": "s_1", "key": "extract", "filename": "dashboard.html", "address": "x",
      "name": "x.zip", "user_id": "1"}
STEP_PAGES = [f"/store/demo/step/{s.key}" for s in STEPS if s.key != "protocol"] + ["/store/demo/step/refresh"]
PAGES = ["/store/demo", "/store/demo/protocol", *STEP_PAGES]
VIEWS = [page + view for page in PAGES for view in ("", "?view=detailed")]


def words(name, n):
    """A text no other text shares a word with, so that any stretch of it can be found."""
    return " ".join(f"{name}{chr(97 + i // 26)}{chr(97 + i % 26)}" for i in range(n))


class Noted:
    """A model that finds no finding for a number, and names findings by their IDs in its note."""
    def settle(self, title, abstract, numbers, claims):
        return [{"n": n["n"], "is": "result", "claim_ids": [], "note": "Findings c_702bc247a3 and c_c9580395d5 differ."} for n in numbers]


PAPER = {name: words(name, 60) for name in ("abstract", "quote", "statement", "located")}


@pytest.fixture
def stores(tmp_path, _project):                                       # noqa: F811
    """A project with every step done, long passages, costs, notes and an uploaded paper."""
    root = tmp_path / "stores"
    root.mkdir()
    store = _project.rename(root / "demo")
    path = store / "studies" / "s_1.json"
    study = read_node(path)
    study.body = f"{PAPER['abstract']} HR 0.44 (0.33 to 0.55) {PAPER['statement']}."
    write_node(study, path)
    for claim_id in ("c_1", "c_2", "c_3"):
        path = store / "claims" / f"{claim_id}.json"
        claim = read_node(path)
        claim.finding.quote = PAPER["quote"]
        write_node(claim.model_copy(update={"evidence": [EvidenceSpan(
            field="finding", section="Results", chunk_id="ch_0123456789", document_sha256="d", quote=PAPER["quote"])]}), path)
    (store / "fulltext").mkdir()
    (store / "fulltext" / "s_1.txt").write_text(f"{PAPER['quote']}. {PAPER['located']} HR 0.71 (0.61 to 0.81).", encoding="utf-8")
    run_fidelity(store, Noted())
    added = add_finding(store, "s_1", passage=f"{PAPER['located']} HR 0.71 (0.61 to 0.81).", effect="HR", value="0.71", low="0.61", high="0.81",
                        outcome="thyroid cancer", intervention="GLP-1 RA", comparator="DPP-4 inhibitors", population="adults", note="privatenote three")
    assert added
    state = load_state(store)
    state.project_name, state.budget_usd = "GLP-1 and cancer", 47.31
    state.spend_usd = {"extract": 21.58, "fidelity": 16.01}
    state.protocol = Protocol(version=1, research_question="Do GLP-1 RAs change cancer risk?", inclusion=["adults"], exclusion=["animals"],
                              scope_string="GLP-1 RA and cancer", picos=Picos(population="adults"))
    save_state(state, store)
    run_synthesis(store, load_profile(), VOCAB)
    build_dashboard(store)
    return root


@pytest.fixture
def config(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"openrouter_api_key": KEY, "unpaywall_email": "someone@example.org"}), encoding="utf-8")
    return path


@pytest.fixture
def own(stores, config):
    """The same project in the ordinary app, for what people do before it is copied."""
    return TestClient(create_app(str(stores), str(config)))


@pytest.fixture
def visitor(stores, config):
    return TestClient(create_app(str(stores), str(config), read_only=True), base_url="https://demo.example.org")


def tree(root):
    return {str(p.relative_to(root)): (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
            for p in sorted(root.rglob("*"))}


def fill(path):
    return re.sub(r"\{(\w+)(?::\w+)?\}", lambda m: ID.get(m.group(1), "x"), path)


def routes(app):
    """Every address of the app. Newer FastAPI versions keep an included router as one entry."""
    def walk(found):
        for route in found:
            if isinstance(route, APIRoute):
                yield from ((method, route.path) for method in route.methods)
            elif hasattr(route, "original_router"):
                yield from walk(route.original_router.routes)
    return list(walk(app.routes))


# ---- what it refuses ------------------------------------------------------------------------

def test_every_request_that_could_change_something_is_refused(visitor, stores):
    before = tree(stores)
    changing = [(m, p) for m, p in routes(visitor.app) if m not in ("GET", "HEAD")]
    assert len(changing) > 40                                    # the app's own list, so a new route is here too
    for method, path in changing:
        for data in ({}, {"confirm": "yes", "action": "review", "confirm_name": "GLP-1 and cancer", "slug": "new"}):
            got = visitor.request(method, fill(path), data=data, follow_redirects=False)
            assert got.status_code == 403, (method, path)
            assert demo.NOTICE in got.text
    for method in ("PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "MOVE"):
        for path in ("/", "/store/demo", "/store/demo/step/extract"):
            assert visitor.request(method, path).status_code == 403
    assert tree(stores) == before and sorted(p.name for p in stores.iterdir()) == ["demo"]


OPEN = {"/", "/healthz", "/favicon.ico", "/store/{slug}", "/store/{slug}/protocol", "/store/{slug}/step/{key}",
        "/store/{slug}/terms/answers", "/store/{slug}/dashboard", "/store/{slug}/dashboard/about",
        "/store/{slug}/dashboard/q/{address}", "/store/{slug}/dashboard/data", "/store/{slug}/dashboard/data/{name}"}


def test_only_the_named_pages_can_be_read(visitor):
    """A page added to the app later is closed here until someone opens it on purpose."""
    reading = {p for m, p in routes(visitor.app) if m == "GET"}
    assert OPEN <= reading
    for path in sorted(reading - OPEN):
        assert visitor.get(fill(path), follow_redirects=False).status_code == 403, path
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert visitor.get(path).status_code == 403


@pytest.mark.parametrize("path", [
    "/store/demo/studies/s_1", "/store/demo/studies/s_1?show=all", "/store/demo/studies/s_1/redo/extract",
    "/store/demo/files/dashboard.html", "/store/demo/fulltext/s_1.txt", "/store/demo/fulltext",
    "/store/demo/files/..%2Ffulltext%2Fs_1.txt", "/store/demo/dashboard/data/..%2F..%2Ffulltext%2Fs_1.txt",
    "/static/logo/..%2F..%2Fdemo%2Ffulltext%2Fs_1.txt", "/dashboard-assets/..%2F..%2Fapp.py",
    "/store/demo/dashboard/findings", "/store/demo/screening/flow.svg", "/store/demo/screening/flow.txt",
    "/saved/extract.1/download", "/checkpoint-bundles/x.zip/download", "/setup", "/checkpoints", "/admin/users"])
def test_no_way_to_a_full_text_a_download_or_the_settings(visitor, path):
    got = visitor.get(path, follow_redirects=False)
    assert got.status_code in (403, 404)
    assert "abstractaa" not in got.text and "locatedaa" not in got.text


def test_a_refused_page_says_why_and_leads_on(visitor):
    page = visitor.get("/store/demo/studies/s_1", headers={"Accept": "text/html"})
    assert page.status_code == 403 and page.headers["content-type"].startswith("text/html")
    assert demo.NOTICE in page.text and demo.README_URL in page.text and 'href="/"' in page.text
    assert visitor.post("/stores", data={"slug": "x"}).json() == {"detail": demo.NOTICE}


# ---- what it shows --------------------------------------------------------------------------

@pytest.mark.parametrize("page", VIEWS)
def test_every_step_page_opens_with_the_line_and_the_link(visitor, page):
    got = visitor.get(page, headers={"Accept": "text/html"})
    assert got.status_code == 200
    text = visitor.get(page).text
    assert demo.NOTICE in text and f'href="{demo.README_URL}"' in text


def test_the_first_page_is_the_project_when_there_is_only_one(visitor, stores):
    got = visitor.get("/", follow_redirects=False)
    assert got.status_code == 307 and got.headers["location"] == "/store/demo"
    other = stores / "other"
    other.mkdir()
    save_state(load_state(stores / "demo").model_copy(update={"project_name": "Second review"}), other)
    page = visitor.get("/")
    assert page.status_code == 200 and "Second review" in page.text and "GLP-1 and cancer" in page.text


class _Page(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.links, self.forms, self.live, self.text, self.off, self.script = [], [], [], [], 0, 0
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        names = dict(attrs)
        if tag == "a" and names.get("href"):
            self.links.append(names["href"])
        if tag == "form":
            self.forms.append(names)
        if tag == "fieldset":
            self.off += "disabled" in names
        if tag in ("button", "input", "select", "textarea") and names.get("type") != "hidden" and not self.off:
            self.live.append((tag, names))
        self.script += tag in ("script", "style")

    def handle_endtag(self, tag):
        self.off -= tag == "fieldset"
        self.script -= tag in ("script", "style")

    def handle_data(self, data):
        if not self.script:
            self.text.append(data)


@pytest.mark.parametrize("page", VIEWS)
def test_buttons_stay_and_are_switched_off_and_no_link_leads_to_a_refusal(visitor, page):
    text = visitor.get(page).text
    seen = _Page(text)
    for form in seen.forms:
        if form.get("method", "get").lower() == "post":
            assert "action" not in form
    for tag, names in seen.live:                       # what still works only reads: searches, copying
        assert "disabled" in names or names.get("type") in ("search", "submit") and "method=\"get\"" in text \
            or tag == "select" or names.get("id") == "flow-copy" or "data-tour-start" in names, names
    for link in {href.split("#")[0] for href in seen.links if href.startswith("/")}:
        assert visitor.get(link, follow_redirects=False).status_code != 403, link


def test_a_link_that_would_open_a_form_is_switched_off_too(visitor):
    page = visitor.get("/store/demo/protocol").text
    assert re.search(r'<a class="btn" data-off aria-disabled="true"[^>]*>Edit protocol</a>', page)
    assert demo.switch_off('<a class="btn" href="/store/demo/step/find?estimate=1">x</a>').count("data-off") == 1
    assert "paid" not in visitor.get("/store/demo").text


def test_a_run_button_is_there_with_the_reason_it_is_off(visitor):
    for page in STEP_PAGES:
        text = visitor.get(page).text
        card = text[text.index('id="step-action"'):]
        card = card[:card.index("</section>")]
        assert "<button" in card and "disabled" in card and demo.NOTICE in card, page
        assert "$" not in card and "Settings this run" not in card


def test_the_dashboard_is_the_public_one(visitor, stores):
    page = visitor.get("/store/demo/dashboard").text
    assert "Read-only demo" in page and "Internal view" not in page and "/dashboard/findings" not in page
    data = json.loads(re.search(r'id="index-data">(.*?)</script>', page, re.S).group(1))
    slug = next(q["k"] for q in data["questions"] if "dpp-4" in q["k"])
    question = visitor.get(f"/store/demo/dashboard/q/{slug}")
    assert question.status_code == 200 and "Reviewer actions" in question.text
    actions = question.text[question.text.index("Reviewer actions"):]
    actions = actions[:actions.index("</div>\n  </div>") if "</div>\n  </div>" in actions else 1500]
    assert "<form" not in actions and actions.count("<button") == actions.count("disabled") >= 4
    assert "reader view" not in question.text and "/studies/" not in question.text
    assert not re.search(r"\bs_\d|\bc_\d", (question.text + page).replace("Title of s_", ""))
    assert visitor.get(f"/store/demo/dashboard/q/{slug[:5]}-{slug[-8:]}", follow_redirects=False).status_code == 307
    assert visitor.get("/store/demo/dashboard/q/none-00000000").status_code == 404


def test_only_the_public_tables_can_be_downloaded(visitor, own, stores, tmp_path):
    from living_evidence.tools.dashboard.public import export_site
    export_site(stores / "demo", tmp_path / "site")
    page = visitor.get("/store/demo/dashboard/data").text
    links = re.findall(r'href="(/store/demo/dashboard/data/[^"]+)"', page)
    assert [link.rsplit("/", 1)[1] for link in links] == ["questions.csv", "estimates.csv", "studies.csv"]
    for link in links:
        got = visitor.get(link)
        assert got.status_code == 200 and got.headers["content-type"].startswith("text/csv")
        assert got.content == (tmp_path / "site" / "data" / link.rsplit("/", 1)[1]).read_bytes()
        assert list(csv.reader(io.StringIO(got.text)))
    assert visitor.get("/store/demo/dashboard/data/state.json").status_code in (403, 404)
    assert own.get("/store/demo/dashboard/data").status_code == 404         # the ordinary app has no such page


# ---- what it never shows --------------------------------------------------------------------

def every_page(client):
    found = {path: client.get(path).text for path in [*VIEWS, "/store/demo/dashboard", "/store/demo/dashboard/about",
                                                      "/store/demo/dashboard/data"]}
    slugs = [q["k"] for q in json.loads(re.search(r'id="index-data">(.*?)</script>', found["/store/demo/dashboard"], re.S).group(1))["questions"]]
    for slug in slugs:
        found[slug] = client.get(f"/store/demo/dashboard/q/{slug}").text
    for name in ("questions", "estimates", "studies"):
        found[name] = client.get(f"/store/demo/dashboard/data/{name}.csv").text
    for query in ("?show=all", "?estimates=look", "?show=missing", "?view=detailed&show=possible", "?q=1",
                  "?view=detailed&estimates=look", "?view=detailed&show=missing", "?view=detailed&q=1"):
        for page in STEP_PAGES:
            found[page + query] = client.get(page + query).text
    return found


@pytest.mark.parametrize("limit", [20, 6, 0])
def test_no_page_holds_more_of_a_paper_than_the_limit(visitor, own, config, limit):
    if limit != 20:
        config.write_text(json.dumps({"public_site": {"passage_words": limit}}))
        visitor = TestClient(create_app(str(own.app.state.stores_root), str(config), read_only=True))
    assert PAPER["quote"] in own.get("/store/demo/step/label?view=detailed").text      # the ordinary app shows it all
    assert PAPER["statement"] in own.get("/store/demo/step/fidelity?view=detailed").text
    shown = 0
    for where, text in every_page(visitor).items():
        for name, whole in PAPER.items():
            parts = whole.split()
            for i in range(len(parts) - limit):
                assert " ".join(parts[i:i + limit + 1]) not in text, (where, name)
            shown += limit > 0 and " ".join(parts[:limit]) in text
    assert shown >= 3 if limit else not shown


def test_a_larger_limit_in_the_settings_does_not_widen_the_demo(own, config):
    config.write_text(json.dumps({"public_site": {"passage_words": 50}}))
    client = TestClient(create_app(str(own.app.state.stores_root), str(config), read_only=True))
    assert " ".join(PAPER["quote"].split()[:21]) not in client.get("/store/demo/step/label?view=detailed").text


def test_no_cost_path_key_note_or_file_name(own, config, stores):
    own.post("/store/demo/studies/s_1/abstract-review", data={"action": "flag", "note": "privatenote one"})
    own.post("/store/demo/studies/s_2/screening", data={"action": "exclude", "note": "privatenote two"})
    own.post("/store/demo/terms/decision", data={"facet": "comparator", "label": "a <b> group", "means": "leave_out"})
    client = TestClient(create_app(str(stores), str(config), read_only=True))
    for where, text in every_page(client).items():
        for private in ("privatenote", KEY, "someone@example.org", str(stores), "config.json", "47.31", "21.58", "16.01",
                        "checkpoint-bundles", "public-site/"):
            assert private not in text, (where, private)
        assert not re.search(r"\$\s?\d|c_702bc247a3", text), where
        assert not re.search(r"(?:/Users/|/home/|/private/|/tmp/)", text), where


def test_an_uploaded_paper_is_counted_without_its_file_name(own, visitor, monkeypatch):
    from living_evidence.webapp.routes import stages
    plain = stages._fulltext_inventory
    monkeypatch.setattr(stages, "_fulltext_inventory", lambda store, **k: {
        **plain(store), "uploaded_studies": [{"study_id": "s_1", "title": "Title one", "pmid": "1", "filename": "smith-signed-copy.pdf"}]})
    assert "smith-signed-copy" in own.get("/store/demo/step/fulltext?view=detailed").text
    from living_evidence.webapp import answers
    answers._kept.clear()
    page = visitor.get("/store/demo/step/fulltext?view=detailed").text
    assert "Title one" in page and "smith-signed-copy" not in page


def test_an_address_cannot_put_words_or_work_on_a_page(visitor, monkeypatch):
    from living_evidence.webapp import pipeline

    def never(*a, **k):
        raise AssertionError("no estimate is made in the demo")
    monkeypatch.setattr(pipeline, "estimate", never)
    monkeypatch.setattr(pipeline, "cost_if_found", never)
    for page in PAGES + ["/store/demo/dashboard", "/"]:
        text = visitor.get(page + "?notice=Send+money&estimate=1&query=madeupsearch&edit=1&deleted=Send+money").text
        assert "Send money" not in text and "madeupsearch" not in text, page
    assert "Do GLP-1 RAs change cancer risk?" in visitor.get("/store/demo/protocol?edit=1").text


def test_nothing_is_written_even_when_the_folder_cannot_be(visitor, stores):
    before = tree(stores)
    every_page(visitor)
    assert tree(stores) == before
    folders = [stores, *(p for p in stores.rglob("*") if p.is_dir())]
    from living_evidence.webapp import answers
    answers._kept.clear()
    for folder in folders:
        folder.chmod(0o555)
    try:
        for where in VIEWS:
            assert visitor.get(where).status_code == 200, where
    finally:
        for folder in folders:
            folder.chmod(0o755)
    assert set(tree(stores)) == set(before)


# ---- how it runs ----------------------------------------------------------------------------

def test_search_engines_are_kept_out_until_the_setting_is_switched_off(visitor, stores, config):
    for path in ("/store/demo", "/store/demo/dashboard", "/store/demo/dashboard/data/studies.csv", "/setup",
                 "/dashboard-assets/app.js"):
        assert visitor.get(path).headers["x-robots-tag"] == "noindex, nofollow", path
    for value, kept_out in ((False, False), (True, True), ("false", True), (None, True)):
        config.write_text(json.dumps({"demo": {"noindex": value}}))
        client = TestClient(create_app(str(stores), str(config), read_only=True))
        assert ("x-robots-tag" in client.get("/store/demo").headers) is kept_out, value
        assert "noindex" not in client.get("/store/demo/dashboard").text


def test_no_sign_in_and_any_host_name(stores, config, monkeypatch):
    monkeypatch.setenv("LE_AUTH_ENABLED", "1")
    client = TestClient(create_app(str(stores), str(config), read_only=True, local_only=True), base_url="https://demo.example.org")
    assert client.get("/store/demo").status_code == 200 and client.app.state.auth_store is None
    assert not (stores.parent / "auth.sqlite3").exists()
    assert "set-cookie" not in client.get("/store/demo").headers


def test_the_start_option(stores, config, monkeypatch, capsys):
    import uvicorn
    from living_evidence.webapp import app as module
    started = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **k: started.update(app=app, **k))
    module.run(["--demo", "--host", "127.0.0.2", "--port", "8001", "--stores-root", str(stores), "--config", str(config)])
    assert started["host"] == "127.0.0.2" and started["port"] == 8001
    state = started["app"].state
    assert state.read_only and not state.auth_enabled and not state.local_only and state.pubmed_fetch is None
    said = capsys.readouterr().out
    assert "read-only demo" in said and "keys" in said and KEY not in said         # it needs none: say so
    with pytest.raises(SystemExit):
        module.run(["--demo", "--auth"])


def test_the_service_starts_the_demo_and_can_write_nothing(stores, config, monkeypatch):
    from living_evidence.webapp import app as module
    unit = (Path(__file__).parents[2] / "deploy" / "demo" / "living-evidence-demo.service").read_text()
    started = {}
    monkeypatch.setattr("uvicorn.run", lambda made, host, port: started.update(app=made, host=host, port=port))
    module.run(re.search(r"^ExecStart=\S+ (.*)$", unit, re.M).group(1).split())
    assert started["app"].state.read_only and (started["host"], started["port"]) == ("127.0.0.2", 8001)
    assert "ReadWritePaths" not in unit and "ProtectSystem=strict" in unit


def test_the_ordinary_app_is_as_it_was(own):
    for page in PAGES:
        got = own.get(page)
        assert demo.NOTICE not in got.text and "x-robots-tag" not in got.headers
    assert own.get("/store/demo/studies/s_1").status_code == 200 and own.get("/setup").status_code == 200
    assert "$" in own.get("/store/demo").text
