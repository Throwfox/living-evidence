"""The full-text page: who still lacks full text, fetching open full text, and filing a PDF."""
import pytest

from living_evidence.tools.state.io import save_state
from living_evidence.tools.state.ledger import Picos, Protocol, new_state

NOW = "2026-12-02T00:00:00+00:00"
INVENTORY = {"studies": 3, "available": 1, "missing": 2, "pending_extraction": 0,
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
        "ingested": ["s_2"], "unmatched": []})

    def no_extraction(*args, **kwargs):
        raise AssertionError("uploading a PDF must not start a paid extraction")

    monkeypatch.setattr(er, "run_extract", no_extraction)
    response = client.post("/store/demo/step/fulltext/upload",
                           files=[("files", ("closed-study.pdf", b"%PDF-1.4 test", "application/pdf"))],
                           follow_redirects=True)
    assert (store / "fulltext" / "ingest" / "closed-study.pdf").is_file()
    assert filed == [str(store)]
    assert "Extract will include it after you confirm its estimate" in response.text
