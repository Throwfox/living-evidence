"""The full-text page: who still lacks full text, fetching open full text, and filing a PDF."""
import pytest

from living_evidence.tools.state.io import save_state
from living_evidence.tools.state.ledger import Picos, Protocol, new_state

NOW = "2026-12-02T00:00:00+00:00"
INVENTORY = {"studies": 3, "available": 1, "missing": 2, "pending_extraction": 0,
             "automatic_studies": [{"study_id": "s_1", "title": "An open cohort", "pmid": "42000001",
                                    "source_label": "PubMed Central", "filename": None,
                                    "pending": False}],
             "uploaded_studies": [],
             "missing_studies": [
                 {"study_id": "s_2", "title": "A closed-access cohort", "pmid": "42314528",
                  "reasons": ["closed access"], "source_outcomes": [], "checked_at": None},
                 {"study_id": "s_3", "title": "A study behind a landing page", "pmid": "42683541",
                  "reasons": ["open-access landing page only"], "source_outcomes": [],
                  "checked_at": None}],
             "warnings": [], "run_id": None, "checked_studies": 3, "has_saved_status": True,
             "selected_studies_only": False}


@pytest.fixture
def project(app_client, monkeypatch):
    import living_evidence.webapp.routes.stages as stages
    client, stores_root, _ = app_client
    store = stores_root / "demo"
    store.mkdir(parents=True)
    state = new_state(str(store), now=NOW)
    state.protocol = Protocol(research_question="q", picos=Picos(population="adults"),
                              scope_string="s")
    save_state(state, store)
    monkeypatch.setattr(stages, "_fulltext_inventory", lambda store, **kw: dict(INVENTORY))
    return client, store


def test_studies_without_full_text_are_listed_with_their_reason(project):
    client, _ = project
    page = client.get("/store/demo/step/fulltext").text
    assert "1 of 3 studies have full text" in page
    assert "A closed-access cohort" in page and "closed access" in page
    assert "PMID 42314528" in page and "open-access landing page only" in page
    assert 'action="/store/demo/step/fulltext/upload"' in page


def test_fetching_open_full_text_needs_no_confirmation_and_calls_no_model(project, monkeypatch):
    from living_evidence.tools.schema import steps
    client, _ = project
    monkeypatch.setattr(steps, "fulltext_step", lambda store, cfg, on_progress=None: {
        "fulltext_verified": 2, "studies_total": 3, "needs_fulltext": [{"study_id": "s_3"}]})
    response = client.post("/store/demo/step/fulltext/run", follow_redirects=False)
    assert response.status_code == 303
    job = client.app.state.jobs.wait("demo")
    assert job.error is None and job.spent_usd == 0
    assert "Full text found for 2 of 3 studies; 1 still need it." in client.get(
        "/store/demo/step/fulltext").text


def test_an_uploaded_pdf_is_filed_and_nothing_is_extracted(project, monkeypatch):
    import living_evidence.tools.ingest.run as ingest
    import living_evidence.tools.pipeline.extract_run as er
    client, store = project
    filed = []
    monkeypatch.setattr(ingest, "run_ingest", lambda store_dir, **kw: filed.append(store_dir) or {
        "matched": [{"pdf": "closed-study.pdf", "study_id": "s_2", "method": "doi", "score": 1.0}],
        "unmatched": [], "ambiguous": [], "errors": []})

    def no_extraction(*args, **kwargs):
        raise AssertionError("uploading a PDF must not start a paid extraction")

    monkeypatch.setattr(er, "run_extract", no_extraction)
    response = client.post("/store/demo/step/fulltext/upload",
                           files=[("files", ("closed-study.pdf", b"%PDF-1.4 test", "application/pdf"))],
                           follow_redirects=True)
    assert (store / "fulltext" / "ingest" / "closed-study.pdf").is_file()
    assert filed == [str(store)]
    assert "Extract will include it after you confirm its estimate" in response.text


def test_pdfs_that_were_not_filed_are_named_and_not_promised_to_extract(project, monkeypatch):
    import living_evidence.tools.ingest.run as ingest
    client, _ = project
    monkeypatch.setattr(ingest, "run_ingest", lambda store_dir, **kw: {
        "matched": [], "unmatched": ["stray.pdf"],
        "ambiguous": [{"pdf": "maybe.pdf", "candidates": ["s_2"],
                       "reason": "title_only_requires_confirmation", "score": 0.91}],
        "errors": [{"pdf": "broken.pdf", "error": "empty-text"}]})
    page = client.post("/store/demo/step/fulltext/upload", files=[
        ("files", ("stray.pdf", b"%PDF-1.4", "application/pdf")),
        ("files", ("maybe.pdf", b"%PDF-1.4", "application/pdf")),
        ("files", ("broken.pdf", b"%PDF-1.4", "application/pdf"))], follow_redirects=True).text
    assert "Extract will include" not in page and "Filed 0" not in page
    assert "stray.pdf matched no study" in page
    assert "maybe.pdf matched a study by its title only" in page
    assert "broken.pdf could not be read" in page


def test_a_full_text_fetch_shows_progress_and_stops_on_cancel(project, monkeypatch):
    import threading
    import living_evidence.tools.pipeline.extract_run as er
    client, _ = project
    entered, release = threading.Event(), threading.Event()

    def fetch(store_dir, *args, on_progress=None, **kw):
        on_progress({"phase": "acquire_fulltext", "i": 1, "n": 3, "detail": "s_1"})
        entered.set()
        assert release.wait(10)
        on_progress({"phase": "acquire_fulltext", "i": 2, "n": 3})
        return {"fulltext_verified": 1, "studies_total": 3, "needs_fulltext": []}

    monkeypatch.setattr(er, "run_acquire_fulltext", fetch)
    client.post("/store/demo/step/fulltext/run")
    assert entered.wait(10)
    assert client.get("/store/demo/run").json()["frame"]["i"] == 1
    client.post("/store/demo/run/cancel")
    release.set()
    assert client.app.state.jobs.wait("demo").stopped == "cancelled"
