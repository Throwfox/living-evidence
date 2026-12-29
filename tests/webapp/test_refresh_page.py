"""Refresh: count what is new since the last search, ask before screening, then the next steps."""
import datetime

import pytest

from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import PhaseState, PhaseStatus, Picos, Protocol, new_state

NOW = "2026-12-02T00:00:00+00:00"


@pytest.fixture
def project(app_client):
    client, stores_root, _ = app_client
    store = stores_root / "demo"
    store.mkdir(parents=True)
    state = new_state(str(store), now=NOW)
    state.protocol = Protocol(research_question="q", picos=Picos(population="adults"),
                              scope_string="s")
    state.query = "glp-1 AND fracture"
    state.watermarks = {"pubmed": "2026-11-01"}
    for phase in ("find", "extract"):
        state.phases[phase] = PhaseState(status=PhaseStatus.done, last_run=NOW)
    save_state(state, store)
    return client, store


def test_refresh_counts_only_new_records_and_asks_before_screening(project, monkeypatch):
    import living_evidence.tools.sources.pubmed as pubmed
    client, _ = project
    asked = []
    monkeypatch.setattr(pubmed, "count_pubmed",
                        lambda query, **kw: asked.append((query, kw.get("mindate"))) or 5)
    first = client.get("/store/demo/step/refresh").text
    assert "Last searched: 2026-11-01" in first and asked == []     # nothing counted until asked
    page = client.get("/store/demo/step/refresh?estimate=1").text
    assert asked == [("glp-1 AND fracture", "2026-11-01")]
    assert "5 records in PubMed" in page and "Confirm and run" in page


def test_refresh_runs_an_incremental_search_and_advances_the_watermark(project, monkeypatch):
    from living_evidence.tools.schema import steps
    client, store = project
    import living_evidence.tools.sources.pubmed as pubmed
    monkeypatch.setattr(pubmed, "count_pubmed", lambda query, **kw: 3)
    seen = {}

    def find_step(store_dir, cfg, cfg_path, **kw):
        seen.update(kw)
        return {"accepted": 2, "rejected": 3, "queued": 0, "total": 5}

    monkeypatch.setattr(steps, "find_step", find_step)
    response = client.post("/store/demo/step/refresh/run", data={"confirm": "yes"},
                           follow_redirects=False)
    assert response.status_code == 303
    job = client.app.state.jobs.wait("demo")
    assert job.error is None and seen["mindate"] == "2026-11-01"
    assert seen["query"] == "glp-1 AND fracture"
    assert load_state(store).watermarks["pubmed"] == datetime.date.today().isoformat()
    page = client.get("/store/demo/step/refresh").text
    assert "Screened 5 records: 2 accepted" in page


def test_after_the_search_refresh_lists_the_next_steps_with_links(project):
    from tests.test_synthesis_run import _Store
    client, store = project
    s = _Store.__new__(_Store)              # one study with a finding, not yet checked
    s.root = store
    (store / "studies").mkdir(exist_ok=True)
    (store / "claims").mkdir(exist_ok=True)
    s.study("s_1")
    s.finding("c_1", "s_1", value=0.8, ci=(0.6, 0.95), label={})
    page = client.get("/store/demo/step/refresh?view=detailed").text
    listing = page.split('id="refresh-next"', 1)[1]
    assert "step/fidelity" not in listing and 'href="/store/demo/step/extract"' in listing
    assert listing.index("/step/fulltext") < listing.index("/step/extract") < listing.index("/step/code")


def test_refresh_without_a_confirmation_does_not_run(project):
    client, _ = project
    assert client.post("/store/demo/step/refresh/run").status_code == 400


def test_refresh_continues_the_search_last_run_and_says_when_it_ran(project, monkeypatch):
    import living_evidence.tools.sources.pubmed as pubmed
    from living_evidence.tools.schema import steps
    from tests.test_steps_module import record_find_run
    client, store = project
    record_find_run(store, "(glp-1 receptor agonist*) AND fracture*", "2026-11-20T10:00:00+00:00")
    asked = []
    monkeypatch.setattr(pubmed, "count_pubmed", lambda query, **kw: asked.append(query) or 5)
    page = client.get("/store/demo/step/refresh?estimate=1").text
    assert asked == ["(glp-1 receptor agonist*) AND fracture*"]
    assert "the search last run in this project, on 2026-11-20" in page
    seen = {}
    monkeypatch.setattr(steps, "find_step", lambda store_dir, cfg, cfg_path, **kw: seen.update(kw) or {
        "accepted": 0, "rejected": 0, "queued": 0, "total": 0})
    client.post("/store/demo/step/refresh/run", data={"confirm": "yes"})
    client.app.state.jobs.wait("demo")
    assert seen["query"] == "(glp-1 receptor agonist*) AND fracture*"


def test_a_first_refresh_says_it_covers_all_dates_and_screens_again(project):
    client, store = project
    state = load_state(store)
    state.watermarks = {}
    save_state(state, store)
    page = client.get("/store/demo/step/refresh").text
    assert "never" not in page
    assert "Refresh has not run in this project yet" in page and "covers all dates" in page
    assert "Find last ran on 2026-12-02" in page
    assert "no search run is on record here" in page      # only the project's query is known


def test_refresh_screens_every_new_record(project, monkeypatch):
    import living_evidence.tools.sources.pubmed as pubmed
    from living_evidence.tools.schema import steps
    client, store = project
    monkeypatch.setattr(pubmed, "count_pubmed", lambda query, **kw: 140)
    seen = {}
    monkeypatch.setattr(steps, "find_step", lambda store_dir, cfg, cfg_path, **kw: seen.update(kw) or {
        "accepted": 0, "rejected": 140, "queued": 0, "total": 140})
    client.post("/store/demo/step/refresh/run", data={"confirm": "yes"})
    assert client.app.state.jobs.wait("demo").error is None
    assert seen["retmax"] == 140 and seen["mindate"] == "2026-11-01"


def test_a_refresh_over_the_pubmed_limit_stops_and_keeps_its_date(project, monkeypatch):
    import living_evidence.tools.sources.pubmed as pubmed
    from living_evidence.tools.schema import steps
    client, store = project
    monkeypatch.setattr(pubmed, "count_pubmed", lambda query, **kw: 12000)
    monkeypatch.setattr(steps, "find_step", lambda *a, **kw: pytest.fail("must not search"))
    client.post("/store/demo/step/refresh/run", data={"confirm": "yes"})
    job = client.app.state.jobs.wait("demo")
    assert "10,000" in (job.error or "")
    assert load_state(store).watermarks["pubmed"] == "2026-11-01"
