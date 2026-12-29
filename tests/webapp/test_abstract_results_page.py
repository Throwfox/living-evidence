"""The abstract check's results in the web app: filters, the words-only list and the four actions."""
import pytest

from living_evidence.tools.review.abstract import load_abstract_reviews
from living_evidence.tools.schema import steps
from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import new_state
from tests.test_abstract_results import Judge, add_claim, add_study
from living_evidence.tools.fidelity.run import run_fidelity

PAGE = "/store/demo/step/fidelity"
REDO = "/store/demo/studies/s_2/redo/"


@pytest.fixture
def project(app_client):
    client, stores_root, config = app_client
    client.cookies.set("le_view", "detailed")            # where the full lists are
    config.write_text('{"openrouter_api_key": "k"}', encoding="utf-8")
    store = stores_root / "demo"
    for number, sid in enumerate(("s_1", "s_2", "s_3"), 1):
        add_study(store, sid, str(number))
    save_state(new_state(str(store), now="2026-12-26T00:00:00+00:00", project_name="Demo"), store)
    run_fidelity(store, Judge({"s_1": "supported", "s_2": "overclaim", "s_3": "words"}))
    return client, store


def test_the_page_shows_problems_with_reason_findings_and_links(project):
    client, _ = project
    page = client.get(PAGE).text
    assert "Main of Title s_2" in page and "why" in page and "HR 0.8 (0.7 to 0.95)" in page
    assert "pubmed.ncbi.nlm.nih.gov/2/" in page and "/store/demo/studies/s_2" in page
    assert page.index('id="study-s_2"') < page.index('id="study-s_1"')
    only = client.get(PAGE + "?show=overclaim").text
    assert 'id="study-s_2"' in only and 'id="study-s_1"' not in only
    assert 'id="study-s_1"' in client.get(PAGE + "?show=nonsense").text


def test_the_page_lists_results_given_only_in_words(project):
    client, _ = project
    page = client.get(PAGE).text
    words = page[page.index('id="words-only"'):]
    assert "Title s_3" in words and "Thyroid cancer did not differ between groups." in words


def test_no_results_yet_shows_no_results_section(project):
    client, store = project
    (store / "fidelity" / "map.json").unlink()
    assert 'id="abstract-results"' not in client.get(PAGE).text


def test_reviewing_and_undoing(project):
    client, store = project
    url = "/store/demo/studies/s_2/abstract-review"
    answer = client.post(url, data={"action": "review", "note": "checked <b>"}, follow_redirects=False)
    assert answer.status_code == 303 and answer.headers["location"].endswith("#study-s_2")
    page = client.get(PAGE).text
    assert "checked &lt;b&gt;" in page and "1 of 3 reviewed" in page
    assert 'id="study-s_2"' not in client.get(PAGE + "?show=open").text
    client.post(url, data={"action": "unreview"})
    assert load_abstract_reviews(store) == {}
    assert client.post(url, data={"action": "other"}).status_code == 400
    assert client.post("/store/demo/studies/s_9/abstract-review",
                       data={"action": "review"}).status_code == 404


def test_a_flag_waits_for_the_first_dashboard(project):
    client, store = project
    url = "/store/demo/studies/s_2/abstract-review"
    client.post(url, data={"action": "flag", "note": "overstated"})
    assert not (store / "dashboard.html").exists()           # none yet: it shows once there is one


def test_flagging_rebuilds_the_dashboard_of_a_grouped_project(app_client):
    from living_evidence.tools.dashboard.build import build_dashboard
    from living_evidence.tools.dashboard.render import read_model
    from tests.test_dashboard_synthesis import _real_store
    client, stores_root, _ = app_client
    stores_root.mkdir()
    store = _real_store(stores_root).rename(stores_root / "demo")
    save_state(new_state(str(store), now="2026-12-26T00:00:00+00:00", project_name="Demo"), store)
    build_dashboard(store)
    url, flag = "/store/demo/studies/s_2/abstract-review", lambda: {s["id"]: s["flag"] for s in read_model(store / "dashboard.html")["studies"]}["s_2"]
    client.post(url, data={"action": "flag", "note": "overstated"})
    client.app.state.jobs.wait("demo")                      # rebuilt in the background
    assert flag() == "overstated"
    client.post(url, data={"action": "unflag"})
    client.app.state.jobs.wait("demo")
    assert flag() is None


ESTIMATE = {"expected": 1.21, "high": 1.82, "calls": 40, "unpriced_models": []}


def test_extracting_again_shows_its_estimate_and_needs_a_yes(project, monkeypatch):
    client, store = project
    ran = []

    def extract(store, cfg, *, dry_run=False, study_ids=None, **kwargs):
        if dry_run:
            return {"would_extract": [{"study_id": study_ids[0]}], "chunks_to_send": 4,
                    "planned_calls": {"a": 40}, "estimated_cost_usd": {"expected": 1.21, "high": 1.82}}
        ran.append(study_ids)
        add_claim(store, "c_new", "s_2", value=0.5)
        return {"studies_extracted": 1, "claims": 2}

    monkeypatch.setattr(steps, "extract_step", extract)
    page = client.get(REDO + "extract").text
    assert "$1.21" in page and "$1.82" in page and "Title s_2" in page
    assert "Standardize terms" in page and "Classify estimates" in page and ran == []
    assert client.post(REDO + "extract").status_code == 400 and ran == []
    client.post(REDO + "extract", data={"confirm": "yes"})
    client.app.state.jobs.wait("demo")
    assert ran == [["s_2"]]
    done = client.get(REDO + "extract").text
    assert 'id="needs-rerun"' in done and "Abstract check" in done
    results = client.get(PAGE).text
    assert "findings changed since this check" in results


def test_checking_again_covers_one_study(project, monkeypatch):
    client, store = project
    ran = []
    monkeypatch.setattr(steps, "fidelity_estimate", lambda store, cfg, study_ids=None: {
        **ESTIMATE, "studies": len(study_ids or [1, 2, 3]), "expected": 0.06, "high": 0.1})
    monkeypatch.setattr(steps, "fidelity_step", lambda store, cfg, on_progress=None, study_ids=None: (
        ran.append(study_ids), {"studies": 3, "supported": 3})[1])
    assert "$0.06" in client.get(REDO + "fidelity").text
    client.post(REDO + "fidelity", data={"confirm": "yes"})
    client.app.state.jobs.wait("demo")
    assert ran == [["s_2"]]
    assert client.get(REDO + "code").status_code == 404
    assert client.get("/store/demo/studies/s_9/redo/extract").status_code == 404


def test_a_used_up_budget_refuses_the_run(project):
    client, store = project
    state = load_state(store)
    state.budget_usd, state.spend_usd = 1.0, {"extract": 1.0}
    save_state(state, store)
    answer = client.post(REDO + "fidelity", data={"confirm": "yes"})
    assert "budget" in answer.text and client.app.state.jobs.get("demo") is None
