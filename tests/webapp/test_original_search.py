"""A project imported with a cohort label where its search should be: the original
search is shown when its file is there, and the label is never used as a search."""
import json

import pytest

from living_evidence.tools.schema import steps
from living_evidence.tools.schema.cli import main
from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import PhaseState, PhaseStatus, Picos, Protocol
from tests.test_steps_module import record_find_run
from tests.webapp.conftest import seed_store

LABEL = "paired-regression-fixed-109"
REAL = '("Glucagon-Like Peptide-1 Receptor Agonists"[Mesh] OR semaglutide) AND cancer'


@pytest.fixture
def project(app_client, monkeypatch):
    import living_evidence.tools.sources.pubmed as pubmed
    client, root, _ = app_client
    store = root / "demo"
    seed_store(store)
    state = load_state(store)
    state.query = LABEL
    state.protocol = Protocol(research_question="q", picos=Picos(population="adults"),
                              scope_string="the scope")
    state.phases["extract"] = PhaseState(status=PhaseStatus.done, last_run="2026-12-01")
    save_state(state, store)
    asked = []
    monkeypatch.setattr(pubmed, "count_pubmed", lambda query, **kw: asked.append(query) or 435)
    return client, store, asked


def _save_file(store):
    (store / steps.SAVED_SEARCH_FILE).write_text(REAL + "\n", encoding="utf-8")


def _escaped(text):
    return text.replace('"', "&#34;")


def test_the_saved_file_stands_in_for_the_label(project):
    _, store, _ = project
    _save_file(store)
    assert steps.search_on_record(store) == {"query": REAL, "source": "saved_file", "date": None}


def test_a_search_run_or_written_here_comes_before_the_file(project):
    _, store, _ = project
    _save_file(store)
    state = load_state(store)
    state.query = "edited on the Protocol page"
    save_state(state, store)
    assert steps.search_on_record(store)["query"] == "edited on the Protocol page"
    record_find_run(store, "run here", "2026-12-20T09:00:00+00:00")
    record_find_run(store, LABEL, "2026-12-21T09:00:00+00:00")          # a mistaken run
    assert steps.search_on_record(store)["query"] == "run here"


def test_without_the_file_the_search_is_not_on_record_and_nothing_is_searched(project):
    client, store, asked = project
    assert steps.search_on_record(store) == {"query": None, "source": "not_recorded", "date": None}
    for query in (None, LABEL):
        with pytest.raises(steps.StepError):
            steps.records_to_screen(store, {}, query=query)
    for key in ("find", "refresh"):
        page = client.get(f"/store/demo/step/{key}?estimate=1").text
        assert "original search is not on record" in page and LABEL not in page
        assert "Confirm and run" not in page
    assert "Count new records" not in client.get("/store/demo/step/refresh").text
    assert asked == []


def test_find_and_refresh_start_from_the_saved_file(project):
    client, store, asked = project
    _save_file(store)
    for key in ("find", "refresh"):
        page = client.get(f"/store/demo/step/{key}?estimate=1").text
        assert _escaped(REAL) in page and "saved with this project" in page and LABEL not in page
    assert asked == [REAL, REAL]


def test_the_project_page_shows_the_search(project):
    client, store, _ = project
    page = client.get("/store/demo").text
    assert "original search is not on record" in page and LABEL not in page
    _save_file(store)
    page = client.get("/store/demo").text
    assert _escaped(REAL) in page.split('id="project-search"')[1].split("</section>")[0]
    record_find_run(store, "run here", "2026-12-20T09:00:00+00:00")
    page = client.get("/store/demo").text
    assert "run here" in page and "2026-12-20" in page


def test_a_project_never_searched_says_so(project):
    client, store, _ = project
    state = load_state(store)
    state.query = None
    save_state(state, store)
    section = client.get("/store/demo").text.split('id="project-search"')[1].split("</section>")[0]
    assert "No search has been written" in section and "the scope" not in section


def test_the_protocol_page_shows_it_and_saving_it_unchanged_keeps_the_results(project):
    client, store, _ = project
    _save_file(store)
    page = client.get("/store/demo/protocol").text
    assert _escaped(REAL) in page and LABEL not in page
    before = (store / "state.json").read_bytes()
    form = {"research_question": "q", "population": "adults", "scope_string": "the scope"}
    client.post("/store/demo/protocol/confirm", data={**form, "query_text": REAL})
    assert (store / "state.json").read_bytes() == before
    client.post("/store/demo/protocol/confirm", data={**form, "query_text": "another search"})
    state = load_state(store)
    assert state.query == "another search" and state.protocol_changed_at


def test_the_command_line_shows_it_and_refuses_the_label(project, capsys):
    _, store, _ = project
    status = ["status", "--store", str(store), "--format", "text"]
    main(status)
    assert "query: not on record" in capsys.readouterr().out
    _save_file(store)
    main(status)
    assert f"query: {REAL}" in capsys.readouterr().out
    assert main(["find", LABEL, "--store", str(store), "--retmax", "5",
                 "--config", str(store / "none.json")]) == 1
    assert "not a PubMed search" in json.loads(capsys.readouterr().out)["error"]


def test_the_older_find_page_does_not_offer_the_label(project):
    client, _, _ = project
    assert f">{LABEL}</textarea>" not in client.get("/store/demo/find").text
