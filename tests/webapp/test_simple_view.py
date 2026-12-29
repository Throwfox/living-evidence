"""Every step page has a Simple view, shown first, and a Detailed one with everything."""
import pytest

from living_evidence.tools.review.terms import read_term_decisions
from living_evidence.webapp.pipeline import STEPS
from tests.test_step_summary import ARM, project as _project          # noqa: F401

PAGES = ["/protocol", *[f"/step/{s.key}" for s in STEPS if s.key != "protocol"]]


@pytest.fixture
def client(app_client, _project):                                     # noqa: F811
    client, stores, config = app_client
    stores.mkdir(exist_ok=True)
    _project.rename(stores / "demo")
    config.write_text('{"openrouter_api_key": "k"}', encoding="utf-8")
    return client


def _post(client, path, **data):
    return client.post(f"/store/demo{path}", data=data, follow_redirects=False)


@pytest.mark.parametrize("page", PAGES)
def test_the_switch_is_on_every_step_page(client, page):
    simple = client.get(f"/store/demo{page}")
    if page == "/protocol":                          # nothing saved yet: the page is the form itself
        assert simple.status_code == 200
        return
    assert 'aria-current="true">Simple<' in simple.text and "view=detailed" in simple.text
    detailed = client.get(f"/store/demo{page}?view=detailed")
    assert 'aria-current="true">Detailed<' in detailed.text and 'class="card fold' not in detailed.text


def test_the_choice_is_kept_for_the_next_page(client):
    client.get("/store/demo/step/label?view=detailed")
    assert 'aria-current="true">Detailed<' in client.get("/store/demo/step/code").text
    client.get("/store/demo/step/label?view=simple")
    assert 'aria-current="true">Simple<' in client.get("/store/demo/step/code").text
    client.get("/store/demo/step/code?view=nonsense")
    assert 'aria-current="true">Simple<' in client.get("/store/demo/step/code").text


def test_simple_leads_with_the_summary_and_leaves_the_lists_to_detailed(client):
    page = client.get("/store/demo/step/fidelity").text
    assert "2 of 4 numeric results" in page and "Needs your attention" in page
    assert page.index("Needs your attention") < page.index('class="card full-list"') and "All 4 studies checked" in page
    detailed = client.get("/store/demo/step/fidelity?view=detailed").text
    assert "2 of 4 numeric results" not in detailed and 'id="abstract-results"' in detailed and 'id="abstract-results"' not in page


def test_a_step_that_still_has_to_run_shows_its_cost_and_not_folded(client, monkeypatch):
    from living_evidence.webapp import pipeline
    monkeypatch.setattr(pipeline, "estimate", lambda *a, **k: {
        "expected": 1.25, "high": 2.5, "calls": 9, "detail": "x", "remaining_budget": 3.0})
    (client.app.state.stores_root / "demo" / "fidelity" / "map.json").unlink()
    page = client.get("/store/demo/step/fidelity").text
    before = page[:page.index('id="step-action"')]
    assert before.count("<details") == before.count("</details>")
    assert "$1.25" in page and "Settings this run will use" in page


def test_nothing_is_run_by_deciding_a_term_and_it_can_be_undone(client):
    store = client.app.state.stores_root / "demo"
    done = _post(client, "/terms/decision", facet="comparator", label=ARM, means="leave_out")
    assert done.status_code == 303 and "/step/code" in done.headers["location"]
    assert "Group%20by%20question" in done.headers["location"]
    assert [d["means"] for d in read_term_decisions(store).values()] == ["leave_out"]
    page = client.get("/store/demo/step/code").text
    assert "Undo" in page and ARM in page
    _post(client, "/terms/decision", facet="comparator", label=ARM, means="undo")
    assert read_term_decisions(store) == {}


@pytest.mark.parametrize("wrong", [{"means": "nonsense"}, {"means": "concept", "concept_ids": "x"},
                                   {"facet": "study", "means": "leave_out"}, {"label": "", "means": "leave_out"}])
def test_a_decision_that_makes_no_sense_changes_nothing(client, wrong):
    fields = {"facet": "comparator", "label": ARM, "means": "leave_out", **wrong}
    assert _post(client, "/terms/decision", **fields).status_code in (303, 400)
    assert read_term_decisions(client.app.state.stores_root / "demo") == {}


def test_wording_from_a_paper_is_shown_as_text(client):
    page = client.get("/store/demo/step/code").text
    assert "a &lt;b&gt; group" in page and "a <b> group" not in page


def test_a_reviewed_study_leaves_the_summary(client):
    done = _post(client, "/studies/s_1/abstract-review", action="review", show="all")
    assert done.status_code == 303
    page = client.get("/store/demo/step/fidelity").text
    assert "Title of s_4" in page and "Title of s_1" not in page and "(PMID 1)" not in page


def test_a_button_without_a_note_field_keeps_the_note(client):
    from living_evidence.tools.fidelity.results import completeness_results
    note = lambda: next(s["review"]["note"] for s in completeness_results(                 # noqa: E731
        client.app.state.stores_root / "demo")["studies"] if s["study_id"] == "s_4")
    _post(client, "/studies/s_4/abstract-review", action="review", note="read it")
    _post(client, "/studies/s_4/abstract-review", action="flag", back="attention")
    assert note() == "read it"
    _post(client, "/studies/s_4/abstract-review", action="review", note="")                 # cleared by hand
    assert not note()


def test_the_saved_protocol_has_both_views(client):
    from living_evidence.tools.state.io import load_state, save_state
    from living_evidence.tools.state.ledger import Picos, Protocol
    store = client.app.state.stores_root / "demo"
    state = load_state(store)
    state.protocol = Protocol(research_question="Does it <work>?", picos=Picos(population="Adults"),
                              inclusion=["cohorts"], scope_string="scope")
    save_state(state, store)
    page = client.get("/store/demo/protocol").text
    assert '<p class="big">Does it &lt;work&gt;?</p>' in page and "No comparison is written down" in page
    assert 'class="card fold' in page and "cohorts" in page
    full = client.get("/store/demo/protocol?view=detailed").text
    assert 'class="card fold' not in full and "Needs your attention" not in full and "cohorts" in full
