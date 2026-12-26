"""Step pages: estimate, confirm, a background run with progress, cancel, and a plain summary."""
import threading

import pytest

from living_evidence.tools.cost.meter import metered_send
from living_evidence.tools.state.io import save_state
from living_evidence.tools.state.ledger import Picos, Protocol, new_state
from living_evidence.webapp import pipeline

NOW = "2026-12-02T00:00:00+00:00"
ESTIMATE = {"expected": 0.0042, "high": 0.0063, "calls": 7, "detail": "3 findings to send",
            "remaining_budget": None, "raw": {}}


@pytest.fixture
def project(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    store = stores_root / "demo"
    store.mkdir(parents=True)
    state = new_state(str(store), now=NOW, project_name="Demo project")
    state.protocol = Protocol(research_question="q", picos=Picos(population="adults"),
                              scope_string="GLP-1 RA and fracture")
    state.query = "glp-1 AND fracture"
    save_state(state, store)
    monkeypatch.setattr(pipeline, "estimate", lambda key, *a, **kw: (
        dict(ESTIMATE) if pipeline.STEP_BY_KEY[key].paid else None))
    return client, store


@pytest.fixture
def blocking(monkeypatch):
    """A run that reports progress, makes one paid call, then waits to be released."""
    entered, release = threading.Event(), threading.Event()

    def runner(key, store, cfg, cfg_path, **params):
        def run(control):
            control.on_progress({"phase": key, "i": 1, "n": 4, "item": "s_1",
                                 "detail": "working on s_1"})
            metered_send(lambda u, h, b: b'{"usage": {"cost": 0.01}}', "u", {}, b"{}")
            entered.set()
            assert release.wait(10)
            control.on_progress({"phase": key, "i": 2, "n": 4})
            return {"labelled": 4, "unchanged": 0, "failed": []}
        return run

    monkeypatch.setattr(pipeline, "runner", runner)
    return entered, release


def _wait(client):
    return client.app.state.jobs.wait("demo")


def test_a_paid_step_shows_its_estimate_and_a_confirm_button(project):
    client, _ = project
    page = client.get("/store/demo/step/label").text
    assert "$0.0042" in page and "$0.0063" in page and "3 findings to send" in page
    assert 'name="confirm" value="yes"' in page and "Confirm and run" in page


def test_a_paid_step_does_not_start_without_confirmation(project, blocking):
    client, _ = project
    response = client.post("/store/demo/step/label/run", follow_redirects=False)
    assert response.status_code == 400 and client.app.state.jobs.get("demo") is None


def test_a_run_starts_in_the_background_and_reports_progress(project, blocking):
    client, store = project
    entered, release = blocking
    response = client.post("/store/demo/step/label/run", data={"confirm": "yes"},
                           follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/store/demo/step/label"
    assert entered.wait(10)
    status = client.get("/store/demo/run").json()
    assert status["running"] is True and status["stage"] == "label"
    assert status["frame"]["detail"] == "working on s_1" and status["frame"]["i"] == 1
    assert status["spent_usd"] == pytest.approx(0.01) and status["done"] is False
    assert 'id="run-panel"' in client.get("/store/demo/step/label").text
    release.set()
    _wait(client)
    done = client.get("/store/demo/run").json()
    assert done["running"] is False and done["done"] is True
    assert done["summary"].startswith("Classified 4 estimates")


def test_a_second_run_is_refused_while_one_is_running(project, blocking):
    client, _ = project
    entered, release = blocking
    client.post("/store/demo/step/label/run", data={"confirm": "yes"})
    assert entered.wait(10)
    response = client.post("/store/demo/step/code/run", data={"confirm": "yes"},
                           follow_redirects=False)
    assert response.status_code == 303 and "notice=" in response.headers["location"]
    assert "already running" in client.get(response.headers["location"]).text
    release.set()
    assert _wait(client).stage == "label"


def test_cancel_ends_the_run_with_a_plain_summary(project, blocking):
    client, store = project
    entered, release = blocking
    client.post("/store/demo/step/label/run", data={"confirm": "yes"})
    assert entered.wait(10)
    assert client.post("/store/demo/run/cancel", follow_redirects=False).status_code == 303
    release.set()
    job = _wait(client)
    assert job.stopped == "cancelled"
    summary = client.get("/store/demo/run").json()["summary"]
    assert summary.startswith("Cancelled after") and "Finished work is kept" in summary


def test_the_find_cancel_button_and_summary_say_a_rerun_pays_again(project, blocking):
    client, _ = project
    entered, release = blocking
    client.post("/store/demo/step/find/run", data={"confirm": "yes", "query": "glp-1 AND fracture"})
    assert entered.wait(10)
    page = client.get("/store/demo/step/find").text
    assert "a rerun starts again and pays again" in page
    client.post("/store/demo/run/cancel")
    release.set()
    _wait(client)
    assert "starts over and pays again" in client.get("/store/demo/run").json()["summary"]


def test_the_page_shows_the_last_summary_after_a_reload(project, blocking):
    client, _ = project
    entered, release = blocking
    client.post("/store/demo/step/label/run", data={"confirm": "yes"})
    release.set()
    _wait(client)
    assert "Classified 4 estimates" in client.get("/store/demo/step/label").text


def test_a_free_step_runs_without_confirmation(project, monkeypatch):
    client, _ = project
    monkeypatch.setattr(pipeline, "runner", lambda key, *a, **kw: (lambda control: {
        "counts": {"questions": 3, "multi_study_questions": 1, "questions_with_two_ratios": 0}}))
    response = client.post("/store/demo/step/synthesize/run", follow_redirects=False)
    assert response.status_code == 303
    assert _wait(client).result["counts"]["questions"] == 3


def test_extract_offers_to_fetch_full_text_first_and_says_what_it_could_add(project, monkeypatch):
    client, _ = project
    monkeypatch.setattr(pipeline, "estimate", lambda key, *a, **kw: {
        **ESTIMATE, "expected": 0.0, "high": 0.0, "calls": 0, "missing_fulltext": 4,
        "if_all_found": {"expected": 5.8, "high": 8.7}, "nothing_to_do": False})
    page = client.get("/store/demo/step/extract").text
    assert "Fetch open full text first (free)" in page and 'action="/store/demo/step/fulltext/run"' in page
    assert "4 studies have no full text on disk" in page and "$8.70" in page


def test_a_step_with_nothing_to_do_offers_no_button(project, monkeypatch):
    client, _ = project
    monkeypatch.setattr(pipeline, "estimate", lambda key, *a, **kw: {
        **ESTIMATE, "expected": 0.0, "high": 0.0, "calls": 0, "missing_fulltext": 0,
        "nothing_to_do": True})
    page = client.get("/store/demo/step/extract").text
    assert "Nothing to do" in page and "Confirm and run" not in page


def test_a_paid_step_needing_no_model_call_says_so_on_its_button(project, monkeypatch):
    client, _ = project
    monkeypatch.setattr(pipeline, "estimate", lambda key, *a, **kw: {
        **ESTIMATE, "expected": 0.0, "high": 0.0, "calls": 0})
    page = client.get("/store/demo/step/code").text
    assert "Run (no model calls needed)" in page and "Confirm and run" not in page


def test_the_refresh_page_has_no_status_badge(project):
    client, _ = project
    page = client.get("/store/demo/step/refresh").text
    assert 'class="stage-status"' not in page


def test_the_browser_icon_request_is_answered(project):
    client, _ = project
    assert client.get("/favicon.ico").status_code == 200


def test_the_find_page_starts_from_the_search_last_run(project):
    from tests.test_steps_module import record_find_run
    client, store = project
    record_find_run(store, "(semaglutide) AND fracture*", "2026-11-20T10:00:00+00:00")
    page = client.get("/store/demo/step/find").text
    assert ">(semaglutide) AND fracture*</textarea>" in page
    assert "the search last run in this project, on 2026-11-20" in page


def test_the_find_page_says_when_no_search_is_on_record(project):
    client, _ = project
    page = client.get("/store/demo/step/find").text
    assert ">glp-1 AND fracture</textarea>" in page and "no search run is on record here" in page


REAL_ESTIMATE = pipeline.estimate


def test_extract_says_once_that_studies_lack_full_text(project, monkeypatch):
    from living_evidence.tools.schema import steps
    client, _ = project
    monkeypatch.setattr(pipeline, "estimate", REAL_ESTIMATE)
    monkeypatch.setattr(steps, "extract_step", lambda store, cfg, **kw: {
        "dry_run": True, "would_extract": [], "chunks_to_send": 0, "no_local_fulltext": 5,
        "kept_outdated": 1, "cannot_chunk": [],
        "planned_calls": {"extractor_a": 0}, "estimated_cost_usd": {"expected": 0.0, "high": 0.0},
        "models": {}, "summary": "No extraction calls would be made. 5 studies have no full text "
                                 "on disk. A real run looks for it online and extracts any it "
                                 "finds; that is not in this estimate. 1 study extracted with an "
                                 "earlier version or recipe would be kept as they are; add "
                                 "--reextract-outdated to redo them."})
    page = client.get("/store/demo/step/extract").text
    assert page.count("no full text on disk") == 1
    assert "--reextract-outdated" not in page          # a command-line flag means nothing here
    assert "No extraction calls would be made." in page
    assert "1 study extracted with an earlier version would be kept as it is." in page


def test_free_steps_still_run_when_the_budget_is_used_up(project, monkeypatch):
    from living_evidence.tools.state.io import load_state
    client, store = project
    state = load_state(store)
    state.budget_usd, state.spend_usd = 1.0, {"label": 1.0}
    save_state(state, store)
    monkeypatch.setattr(pipeline, "runner", lambda key, *a, **kw: (lambda control: {"counts": {}}))
    response = client.post("/store/demo/step/synthesize/run", follow_redirects=False)
    assert response.status_code == 303 and "notice=" not in response.headers["location"]
    assert client.app.state.jobs.wait("demo").error is None
    refused = client.post("/store/demo/step/label/run", data={"confirm": "yes"}, follow_redirects=True)
    assert "used up" in refused.text


def test_find_screens_every_record_it_counted(project, monkeypatch):
    import living_evidence.tools.sources.pubmed as pubmed
    client, _ = project
    monkeypatch.setattr(pipeline, "estimate", REAL_ESTIMATE)
    monkeypatch.setattr(pubmed, "count_pubmed", lambda query, **kw: 2400)
    page = client.get("/store/demo/step/find?estimate=1").text
    assert "2400 records in PubMed" in page and 'name="retmax" value="2400"' in page
    seen = {}
    monkeypatch.setattr(pipeline, "runner", lambda key, *a, **kw: seen.update(kw) or (
        lambda control: {"total": 0}))
    client.post("/store/demo/step/find/run", data={"confirm": "yes", "query": "glp-1 AND fracture",
                                                   "retmax": "2400"})
    client.app.state.jobs.wait("demo")
    assert seen["retmax"] == 2400


def test_a_search_over_the_pubmed_limit_cannot_be_run(project, monkeypatch):
    import living_evidence.tools.sources.pubmed as pubmed
    client, _ = project
    monkeypatch.setattr(pipeline, "estimate", REAL_ESTIMATE)
    monkeypatch.setattr(pubmed, "count_pubmed", lambda query, **kw: 12000)
    page = client.get("/store/demo/step/find?estimate=1").text
    assert "at most 10,000" in page and "Confirm and run" not in page


def test_an_estimate_names_models_it_has_no_price_for(project, monkeypatch):
    client, _ = project
    monkeypatch.setattr(pipeline, "estimate", lambda key, *a, **kw: {
        **ESTIMATE, "unpriced_models": ["acme/new-model"]})
    page = client.get("/store/demo/step/label").text
    assert "No price is known for acme/new-model" in page
