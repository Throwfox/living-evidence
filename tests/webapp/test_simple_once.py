"""The Simple view shows each study, finding, term and step once: what needs a person is not
listed again below. The full lists are in Detailed, and Simple links to them."""
import html
import re
from html.parser import HTMLParser

import pytest

from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Study
from living_evidence.tools.synthesis.profile import load_profile
from living_evidence.tools.synthesis.results import term_results
from living_evidence.tools.synthesis.term_effects import TermEffects
from living_evidence.webapp.pipeline import STEPS
from tests.test_step_summary import ARM, project as _project                         # noqa: F401
from tests.test_synthesis_run import DPP4, VOCAB, _Store

PAGES = ["find", "fulltext", "extract", "fidelity", "code", "label", "synthesize", "dashboard", "refresh"]
FULL_LIST = {"fulltext": ["fulltext-collected", "fulltext-missing"], "extract": ["studies", "repeats"],
             "fidelity": ["abstract-results"], "code": ["terms"], "label": ["estimates"], "refresh": ["refresh-next"]}


class _Places(HTMLParser):
    """The text and links of a page, one entry for each row (article, table row or list
    item, with all that is in it) and one for everything outside the rows."""

    def __init__(self, page):
        super().__init__()
        self.found, self.open, self.silent = [[]], [], 0
        self.feed(page[page.index("<h1>"):])
        self.found = [" ".join(" ".join(place).split()) for place in self.found]

    def handle_starttag(self, tag, attrs):
        self.silent += tag in ("script", "style")
        if tag in ("article", "tr", "li"):
            if not self.open:
                self.found.append([])
            self.open.append(tag)
        self._add(" ".join(v for k, v in attrs if v and k in ("id", "href", "action", "value", "data-src")))

    def handle_endtag(self, tag):
        self.silent -= tag in ("script", "style")
        if tag in self.open:
            del self.open[self.open.index(tag):]

    def handle_data(self, data):
        if not self.silent:
            self._add(data)

    def _add(self, text):
        self.found[-1 if self.open else 0].append(text)


def places(page, item):
    return sum(bool(re.search(rf"(?<!\w){re.escape(item)}(?!\w)", place)) for place in _Places(page).found)


@pytest.fixture
def client(app_client, _project, monkeypatch):                        # noqa: F811
    """A project in which every step has something that needs a person."""
    from living_evidence.agent import term_readings
    from living_evidence.tools.claims.repeats_store import set_repeats_aside
    from living_evidence.tools.dashboard.build import build_dashboard
    client, stores, config = app_client
    stores.mkdir(exist_ok=True)
    store = _project.rename(stores / "demo")
    s = _Store.__new__(_Store)
    s.root = store
    s.study("s_5")                                                     # nothing extracted
    s.finding("c_2c", "s_2", ci=(0.5, 0.95), label={})                 # c_2 with another interval
    for folder, n in (("_queue", 8), ("_rejected", 9)):
        (store / folder).mkdir()
        write_node(Study(study_id=f"s_{n}", venue_type="peer-reviewed-journal", title=f"Title of s_{n}",
                         identifiers={"pmid": str(n)}), store / folder / f"s_{n}.json")
    set_repeats_aside(store)
    build_dashboard(store)
    config.write_text('{"openrouter_api_key": "k"}', encoding="utf-8")

    def read(*_args, **_more):
        return {"effects": TermEffects(store, load_profile(), VOCAB),
                "readings": lambda rows: [[("concept", [DPP4], "DPP-4 inhibitors")]] * len(rows)}
    monkeypatch.setattr(term_readings, "term_effects_and_readings", read)
    return client


def _get(client, step, view="simple"):
    return client.get(f"/store/demo/step/{step}?view={view}").text


def _items(client, step):
    store = client.app.state.stores_root / "demo"
    if step in ("refresh", "dashboard"):
        return [s.title for s in STEPS if s.key not in ("protocol", "find", "dashboard")]
    named = [p.stem for d in ("studies", "claims", "_queue", "_rejected") for p in (store / d).glob("?_*.json")]
    named += [f"PMID {n}" for n in range(1, 10)] if step != "code" else []       # there they are only named
    return named + [f"Title of s_{n}" for n in range(1, 10)] + [t["label"] for t in term_results(store)["terms"]
                                                                if step == "code"]


@pytest.mark.parametrize("step", PAGES)
def test_simple_shows_each_item_once(client, step):
    page = _get(client, step)
    assert "Needs your attention" in page
    assert {item: n for item in _items(client, step) if (n := places(page, item)) > 1} == {}


@pytest.mark.parametrize("step, items", [
    ("find", ["s_1", "s_8", "s_9"]), ("fulltext", ["s_1", "s_5"]), ("extract", ["s_2", "s_5"]),
    ("fidelity", ["s_1", "s_4"]), ("code", [ARM, "a <b> group"]), ("label", ["Title of s_1"]),
    ("synthesize", ["A wording has no standard code"]), ("refresh", ["Group by question"]),
    ("dashboard", ["Group by question"])])
def test_what_needs_a_person_is_still_there(client, step, items):
    page = _get(client, step)
    assert [places(page, item) for item in items] == [1] * len(items)


@pytest.mark.parametrize("step", FULL_LIST)
def test_the_full_lists_are_in_detailed_and_simple_links_to_them(client, step):
    simple, detailed = _get(client, step), _get(client, step, "detailed")
    for anchor in FULL_LIST[step]:
        assert f'id="{anchor}"' in detailed and f'id="{anchor}"' not in simple
    links = re.findall(r'<p class="card full-list">.*?<a href="([^"]+)">See (?:it|them) in Detailed</a></p>', simple, re.S)
    assert links and {html.unescape(link).split("#")[1] for link in links} <= set(FULL_LIST[step])
    assert all("view=detailed" in link for link in links)


@pytest.mark.parametrize("step", PAGES)
def test_every_link_to_a_list_opens_that_list(client, step):
    page = _get(client, step)
    links = {html.unescape(a) for a in re.findall(r'href="(/store/demo/step/[^"]+#[^"]+)"', page)}
    for link in links:
        client.cookies.clear()                                         # as someone who uses Simple
        address, anchor = link.split("#")
        assert f'id="{anchor}"' in client.get(address).text, link


def test_a_decided_term_is_listed_once(client):
    client.post("/store/demo/terms/decision", data={"facet": "comparator", "label": ARM, "means": "leave_out"})
    page = _get(client, "code")
    assert "Undo" in page and places(page, ARM) == 1


def test_repeats_can_still_be_looked_for_in_simple(client):
    import shutil
    shutil.rmtree(client.app.state.stores_root / "demo" / "repeats")
    assert "Look for repeats (free)" in _get(client, "extract")


# ---- Full text: what can be done about one study ----

def _rows(page):
    return re.findall(r'<article class="needs-item">.*?</article>', page, re.S)


def test_each_missing_study_can_be_searched_for_again_or_given_its_pdf(client):
    rows = _rows(_get(client, "fulltext"))
    assert len(rows) == 5
    for row in rows:
        study = re.search(r"Title of (s_\d)", row).group(1)
        assert f'action="/store/demo/studies/{study}/fulltext-search"' in row and "Search again" in row
        upload = re.search(r'<form[^>]*action="/store/demo/step/fulltext/upload"[^>]*>.*?</form>', row, re.S).group(0)
        assert 'enctype="multipart/form-data"' in upload and "Upload PDF" in upload
        assert f'name="study_id" value="{study}"' in upload and 'type="file"' in upload
    assert 'id="fulltext-add"' in _get(client, "fulltext")              # several PDFs at once


def test_the_studies_that_matter_most_to_the_dashboard_come_first(client):
    rows = _rows(_get(client, "fulltext"))
    order = [re.search(r"Title of (s_\d)", row).group(1) for row in rows]
    assert set(order[:3]) == {"s_1", "s_2", "s_3"} and "In 1 question with several studies" in rows[0]
    assert "In no question" not in rows[-1] and "Not extracted" in rows[-1]


def _search(client, study="s_5"):
    return client.post(f"/store/demo/studies/{study}/fulltext-search", follow_redirects=False)


@pytest.mark.parametrize("found, said", [
    ("fulltext_verified", "Full text found for PMID 5."),
    ("needs_fulltext", "No open full text was found for PMID 5. You can upload its PDF."),
    ("fulltext_errors", "A source did not answer, so the search for PMID 5 is not complete.")])
def test_searching_again_looks_for_that_study_only(client, monkeypatch, found, said):
    from living_evidence.tools.pipeline import extract_run
    asked = []

    def acquire(store, *, study_ids=None, **_more):
        asked.append(study_ids)
        entry = {"study_id": "s_5", "pmid": "5", "title": "Title of s_5"}
        return {"fulltext_verified": 0, "needs_fulltext": [], "fulltext_errors": [], "studies_total": 1,
                "selected_study_ids": study_ids, "fulltext_resolutions": [entry],
                found: 1 if found == "fulltext_verified" else [entry]}
    monkeypatch.setattr(extract_run, "run_acquire_fulltext", acquire)
    done = _search(client)
    assert done.status_code == 303 and done.headers["location"].startswith("/store/demo/step/fulltext")
    job = client.app.state.jobs.wait("demo")
    assert asked == [["s_5"]] and job.error is None and job.spent_usd == 0
    assert said in _get(client, "fulltext")


def test_a_search_for_one_study_can_be_cancelled_and_waits_for_other_runs(client, monkeypatch):
    import threading
    from living_evidence.webapp import pipeline
    go = threading.Event()
    monkeypatch.setattr(pipeline, "runner", lambda *a, **k: lambda control: go.wait(5))
    _search(client)
    assert "already" in _search(client).headers["location"]
    stopped = client.post("/store/demo/run/cancel", follow_redirects=False)
    assert stopped.headers["location"].startswith("/store/demo/step/fulltext")
    go.set()
    client.app.state.jobs.wait("demo")
    assert _search(client, "s_77").status_code == 404


@pytest.mark.parametrize("matched, said", [
    ("s_5", "Filed 1 PDF to its study."),
    ("s_4", "paper.pdf is the paper of PMID 4, so it was filed there and not to PMID 5.")])
def test_a_pdf_from_a_studys_row_says_so_when_it_is_another_paper(client, monkeypatch, matched, said):
    import living_evidence.tools.ingest.run as ingest
    monkeypatch.setattr(ingest, "run_ingest", lambda store, **kw: {
        "matched": [{"pdf": "paper.pdf", "study_id": matched, "method": "doi", "score": 1.0}],
        "unmatched": [], "ambiguous": [], "errors": []})
    page = client.post("/store/demo/step/fulltext/upload", data={"study_id": "s_5"},
                       files=[("files", ("paper.pdf", b"%PDF-1.4", "application/pdf"))]).text
    assert said in page
