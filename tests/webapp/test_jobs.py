"""Long stages (find, extract) run as background jobs: the POST returns at once,
the page polls /progress for a live bar, and a second run on the same store is
refused instead of racing the first one."""
import json
import threading

import pytest

from tests.webapp.conftest import seed_store
from living_evidence.tools.schema.mdio import read_node, write_md, write_node
from living_evidence.tools.schema.models import Relevance, Study, Verification, VenueType
from living_evidence.webapp.jobs import JobBusy, JobRegistry


def _state(store):
    return json.loads((store / "state.json").read_text(encoding="utf-8"))


@pytest.fixture
def demo(app_client):
    client, stores_root, config_path = app_client
    store = stores_root / "demo"
    seed_store(store)
    config_path.write_text(json.dumps({"openrouter_api_key": "k", "ncbi_api_key": "n",
                                       "citation_verify_cmd": ["true"]}), encoding="utf-8")
    return client, store


@pytest.fixture
def blocking_extract(monkeypatch):
    """Fake run_extract that reports progress, then waits until released."""
    import living_evidence.tools.pipeline.extract_run as er
    release, entered, calls = threading.Event(), threading.Event(), []

    def fake(store_dir, extractor, **kw):
        calls.append(store_dir)
        on_progress = kw["on_progress"]
        on_progress({"phase": "extract", "i": 1, "n": 2, "item": "s_1", "stage": "verify",
                     "detail": "verifying claim 3/10", "sub_i": 3, "sub_n": 10})
        entered.set()
        assert release.wait(10)
        return {"studies_extracted": 1, "claims": 2, "flagged_claims": 0, "needs_fulltext": []}

    monkeypatch.setattr(er, "run_extract", fake)
    return release, entered, calls


def _jobs(client):
    return client.app.state.jobs


# ---- registry ----------------------------------------------------------------

def test_registry_refuses_a_second_job_for_the_same_store(tmp_path):
    jobs, release = JobRegistry(), threading.Event()
    jobs.start("demo", "extract", tmp_path, lambda on_progress: release.wait(10) and {"ok": 1})
    with pytest.raises(JobBusy) as busy:
        jobs.start("demo", "find", tmp_path, lambda on_progress: {})
    assert busy.value.job.stage == "extract"
    other = tmp_path / "other"
    other.mkdir()
    jobs.start("other", "find", other, lambda on_progress: {"n": 1})  # other stores unaffected
    release.set()
    assert jobs.wait("demo").result == {"ok": 1}
    assert jobs.wait("other").result == {"n": 1}


def test_registry_captures_errors_and_frees_the_store(tmp_path):
    jobs = JobRegistry()

    def boom(on_progress):
        raise RuntimeError("judge exploded")

    jobs.start("demo", "extract", tmp_path, boom)
    job = jobs.wait("demo")
    assert job.done and job.result is None and "judge exploded" in job.error
    assert jobs.running("demo") is None
    jobs.start("demo", "extract", tmp_path, lambda on_progress: {})  # store is free again
    assert jobs.wait("demo").error is None


# ---- extract -----------------------------------------------------------------

def test_extract_post_returns_immediately_and_progress_is_live(demo, blocking_extract):
    client, store = demo
    release, entered, calls = blocking_extract

    r = client.post("/store/demo/extract", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/store/demo/extract"
    assert entered.wait(10)

    p = client.get("/store/demo/progress").json()
    assert p["running"] is True and p["stage"] == "extract"
    assert p["frame"]["stage"] == "verify" and p["frame"]["sub_i"] == 3
    assert p["frame"]["detail"] == "verifying claim 3/10"
    assert p["frame_age_s"] is not None and p["elapsed_s"] >= 0

    page = client.get("/store/demo/extract").text
    assert 'id="job-progress"' in page
    assert "Run extract" in page and "disabled" in page

    release.set()
    job = _jobs(client).wait("demo")
    assert job.error is None
    assert client.get("/store/demo/progress").json()["running"] is False
    assert _state(store)["phases"]["extract"]["counts"]["claims"] == 2
    assert "Extract result" in client.get("/store/demo/extract").text
    assert calls == [str(store)]


def test_second_extract_while_running_is_refused_not_duplicated(demo, blocking_extract):
    client, store = demo
    release, entered, calls = blocking_extract
    client.post("/store/demo/extract", follow_redirects=False)
    assert entered.wait(10)

    r = client.post("/store/demo/extract", follow_redirects=False)
    assert r.status_code == 303 and "warning=" in r.headers["location"]
    assert "Extract is already running" in client.get(r.headers["location"]).text
    release.set()
    _jobs(client).wait("demo")
    assert len(calls) == 1


def test_other_stage_posts_are_refused_while_a_job_runs(demo, blocking_extract):
    client, store = demo
    release, entered, _ = blocking_extract
    client.post("/store/demo/extract", follow_redirects=False)
    assert entered.wait(10)
    try:
        assert client.post("/store/demo/normalize", data={}).status_code == 409
        assert client.post("/store/demo/mismatch", data={"threshold": "0.25"}).status_code == 409
    finally:
        release.set()
        _jobs(client).wait("demo")


def test_extract_job_error_is_shown_on_the_page(demo, monkeypatch):
    client, store = demo
    import living_evidence.tools.pipeline.extract_run as er

    def boom(*a, **k):
        raise RuntimeError("OpenRouter 502")

    monkeypatch.setattr(er, "run_extract", boom)
    client.post("/store/demo/extract", follow_redirects=False)
    _jobs(client).wait("demo")
    assert "OpenRouter 502" in client.get("/store/demo/progress").json()["error"]
    assert "OpenRouter 502" in client.get("/store/demo/extract").text


def test_extract_missing_key_still_fails_fast(app_client):
    client, stores_root, config_path = app_client
    seed_store(stores_root / "demo")
    assert client.post("/store/demo/extract").status_code == 400
    assert _jobs(client).get("demo") is None


def test_extract_page_shows_per_paper_status_and_counts(demo):
    client, store = demo
    (store / "fulltext").mkdir()
    write_md(Study(study_id="s_2", venue_type=VenueType.peer_reviewed_journal,
                   title="Paper with a PDF", study_type="primary"),
             store / "studies" / "s_2.json", body="abstract")
    (store / "fulltext" / "s_2.txt").write_text("full text", encoding="utf-8")

    page = client.get("/store/demo/extract").text
    assert "Paper with a PDF" in page and "S1" in page
    assert "Full text ready" in page and "Not run yet" in page
    assert 'data-count="fulltext_ready">1<' in page
    assert 'data-count="total">2<' in page


def test_progress_endpoint_when_idle(demo):
    client, _ = demo
    assert client.get("/store/demo/progress").json() == {"running": False, "stage": None}


# ---- find --------------------------------------------------------------------

def test_find_post_runs_in_background_and_reports_search_steps(demo, monkeypatch):
    client, store = demo
    import living_evidence.tools.sources.pubmed as pm
    import living_evidence.tools.sources.clinicaltrials as ct
    import living_evidence.tools.pipeline.find_digest as fd
    import living_evidence.tools.sources.literature_search_sources as lss
    monkeypatch.setattr(pm, "search_pubmed", lambda *a, **k: [])
    monkeypatch.setattr(ct, "search_clinicaltrials", lambda *a, **k: [])
    monkeypatch.setattr(lss, "fetch_extra_records", lambda q, **k: ([], {}, {}))
    seen = []

    def fake_digest(*a, **k):
        k["on_progress"]({"phase": "find", "stage": "screen", "i": 1, "n": 1, "item": "P"})
        seen.extend(json.loads((store / ".progress.json").read_text(encoding="utf-8"))["recent"])
        return {"accepted": 1, "queued": 0, "rejected": 0, "flagged": 0, "total": 1, "trials": 0}

    monkeypatch.setattr(fd, "run_find_digest", fake_digest)
    r = client.post("/store/demo/find", data={"query": "q", "retmax": "5"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/store/demo/find"
    assert _jobs(client).wait("demo").error is None
    assert any("PubMed" in line for line in seen)
    assert _state(store)["phases"]["find"]["status"] == "done"
    page = client.get("/store/demo/find").text
    assert "<strong>1</strong><span>Accepted</span>" in page and "Go to Extract" in page


# ---- find triage: reasons ------------------------------------------------------

def _queued(store):
    for d in ("_queue", "_rejected"):
        (store / d).mkdir(exist_ok=True)
    write_node(Study(study_id="s_q1", venue_type=VenueType.peer_reviewed_journal, title="Queued paper",
                     verification=Verification(status="unverified", note="citation not found")),
               store / "_queue" / "s_q1.json")


def test_queue_accept_and_reject_record_the_reviewer_reason(demo):
    client, store = demo
    _queued(store)
    client.post("/store/demo/find/queue/accept",
                data={"study_id": "s_q1", "note": "DOI checked by hand"}, follow_redirects=False)
    accepted = read_node(store / "studies" / "s_q1.json")
    assert "manually accepted" in accepted.verification.note
    assert "DOI checked by hand" in accepted.verification.note
    assert "DOI checked by hand" in client.get("/store/demo/find").text

    write_node(Study(study_id="s_q2", venue_type=VenueType.peer_reviewed_journal, title="Q2",
                     verification=Verification(status="unverified", note="x")),
               store / "_queue" / "s_q2.json")
    client.post("/store/demo/find/queue/reject",
                data={"study_id": "s_q2", "note": "retracted"}, follow_redirects=False)
    assert "retracted" in read_node(store / "_rejected" / "s_q2.json").verification.note


def test_find_page_shows_the_ai_screening_reason_per_reviewer(demo):
    client, store = demo
    (store / "_rejected").mkdir()
    write_node(Study(study_id="s_r1", venue_type=VenueType.peer_reviewed_journal, title="Antiviral study",
                     relevance=Relevance(relevant=False, confidence=0.9,
                                         reason="A(0.95): antivirals, not vaccines | B(1.0): wrong intervention")),
               store / "_rejected" / "s_r1.json")
    page = client.get("/store/demo/find").text
    assert "A(0.95): antivirals, not vaccines" in page
    assert "B(1.0): wrong intervention" in page
    assert "90%" in page  # confidence shown


def test_queue_accept_refused_while_find_runs(demo, monkeypatch):
    client, store = demo
    _queued(store)
    release = threading.Event()
    _jobs(client).start("demo", "find", store, lambda on_progress: release.wait(10) and {})
    try:
        r = client.post("/store/demo/find/queue/accept", data={"study_id": "s_q1"}, follow_redirects=False)
        assert r.status_code == 303 and "warning=" in r.headers["location"]
        assert (store / "_queue" / "s_q1.json").exists()
    finally:
        release.set()
        _jobs(client).wait("demo")
