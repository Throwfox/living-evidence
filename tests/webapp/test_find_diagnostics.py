"""Find page: when PubMed returns nothing, explain which clause emptied the search.
`explain_zero_hits` is faked everywhere here (the webapp conftest also fakes it
for every other test), so nothing touches the network."""
import json

import pytest

from tests.webapp.conftest import seed_store
from living_evidence.tools.sources import pubmed_diagnose

DIAG = {
    "blocks": [
        {"op": "", "text": '("covid"[tiab] OR <b>x</b>)', "cumulative": 120, "alone": None},
        {"op": "AND", "text": '("zzzz"[tiab])', "cumulative": 0, "alone": 0},
    ],
    "first_zero_block": 1,
    "culprit": "clause_alone",
    "suspicious_phrases": ["Any vaccine (broad"],
    "message": "Canned explanation about clause two.",
}
EMPTY = {"accepted": 0, "queued": 0, "rejected": 0, "flagged": 0, "total": 0, "trials": 0}


@pytest.fixture
def find_env(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    store = stores_root / "demo"
    seed_store(store)
    config_path.write_text(json.dumps({"ncbi_api_key": "n", "citation_verify_cmd": ["true"]}),
                           encoding="utf-8")
    import living_evidence.tools.sources.pubmed as pm
    import living_evidence.tools.sources.clinicaltrials as ct
    import living_evidence.tools.pipeline.find_digest as fd
    import living_evidence.tools.sources.literature_search_sources as lss
    monkeypatch.setattr(pm, "search_pubmed", lambda *a, **k: [])
    monkeypatch.setattr(ct, "search_clinicaltrials", lambda *a, **k: [])
    monkeypatch.setattr(lss, "fetch_extra_records", lambda q, **k: ([], {}, {}))
    monkeypatch.setattr(fd, "run_find_digest", lambda *a, **k: dict(EMPTY))
    return client, store, monkeypatch, pm


def _run(client, query="q"):
    r = client.post("/store/demo/find", data={"query": query, "retmax": "5"}, follow_redirects=False)
    assert r.status_code == 303
    job = client.app.state.jobs.wait("demo")
    return job, client.get("/store/demo/find").text


def test_zero_hit_search_shows_the_explanation_card(find_env):
    client, store, mp, _ = find_env
    seen = {}

    def fake(query, **kw):
        seen["query"], seen["kw"] = query, kw
        return DIAG

    mp.setattr(pubmed_diagnose, "explain_zero_hits", fake)
    job, page = _run(client, query="my pubmed query")
    assert job.error is None
    assert seen["query"] == "my pubmed query" and seen["kw"] == {"api_key": "n"}
    assert "Retrieved 0 paper(s)" in page
    assert "Why PubMed found nothing" in page
    assert "Canned explanation about clause two." in page
    assert '<td class="num">120</td>' in page and '<td class="num">0</td>' in page
    assert page.count("no matches from here") == 1
    assert "Any vaccine (broad" in page
    assert "regenerate it in the Protocol step" in page
    # everything is escaped
    assert "&lt;b&gt;x&lt;/b&gt;" in page and "<b>x</b>" not in page
    # stored with the run, so it is in the technical details too
    assert '"diagnostics"' in page and '"culprit": "clause_alone"' in page
    stored = json.loads((store / "state.json").read_text(encoding="utf-8"))
    assert stored["phases"]["find"]["status"] == "done"


def test_no_card_when_the_explainer_has_nothing_to_say(find_env):
    client, _, mp, _ = find_env
    mp.setattr(pubmed_diagnose, "explain_zero_hits", lambda *a, **k: None)
    job, page = _run(client)
    assert job.error is None
    assert "Retrieved 0 paper(s)" in page
    assert "Why PubMed found nothing" not in page and '"diagnostics"' not in page


def test_explainer_failure_never_fails_the_find_run(find_env):
    client, store, mp, _ = find_env

    def boom(*a, **k):
        raise RuntimeError("explainer exploded")

    mp.setattr(pubmed_diagnose, "explain_zero_hits", boom)
    job, page = _run(client)
    assert job.error is None
    assert "Retrieved 0 paper(s)" in page and "Why PubMed found nothing" not in page
    stored = json.loads((store / "state.json").read_text(encoding="utf-8"))
    assert stored["phases"]["find"]["status"] == "done"


def test_explainer_not_called_when_pubmed_returns_records(find_env):
    client, _, mp, pm = find_env
    calls = []
    mp.setattr(pm, "search_pubmed", lambda *a, **k: ["a-record"])
    mp.setattr(pubmed_diagnose, "explain_zero_hits", lambda *a, **k: calls.append(a) or DIAG)
    job, page = _run(client)
    assert job.error is None and calls == []
    assert "Why PubMed found nothing" not in page


def test_explainer_not_called_when_pubmed_not_searched_or_query_blank(find_env):
    client, store, mp, _ = find_env
    calls = []
    mp.setattr(pubmed_diagnose, "explain_zero_hits", lambda *a, **k: calls.append(a) or DIAG)
    from living_evidence.webapp.routes import stages
    cfg = {"citation_verify_cmd": ["true"]}
    stages._run_find(cfg, store.parent / "config.json", store, "q", 5, "", "", "",
                     databases=["clinicaltrials"])
    stages._run_find(cfg, store.parent / "config.json", store, "   ", 5, "", "", "",
                     databases=["pubmed"])
    assert calls == []


def test_progress_step_and_result_carry_the_diagnostics(find_env):
    _, store, mp, _ = find_env
    mp.setattr(pubmed_diagnose, "explain_zero_hits", lambda *a, **k: DIAG)
    from living_evidence.webapp.routes import stages
    events = []
    result = stages._run_find({"citation_verify_cmd": ["true"]}, store.parent / "config.json",
                              store, "q", 5, "", "", "", on_progress=events.append,
                              databases=["pubmed"])
    assert result["diagnostics"] == {"pubmed": DIAG}
    assert any(e.get("detail") == "Checking why PubMed found nothing" for e in events)
    json.dumps(result)  # renders through tojson


def test_explainer_not_called_when_esearch_found_ids_but_efetch_returned_nothing(find_env):
    # esearch matched papers; a failed/empty efetch is a different problem and must not
    # be reported as "no clause matches".
    client, store, mp, pm = find_env
    calls = []

    def ids_but_no_records(*a, audit=None, **k):
        audit["requested_ids"] = ["111", "222"]
        return []

    mp.setattr(pm, "search_pubmed", ids_but_no_records)
    mp.setattr(pubmed_diagnose, "explain_zero_hits", lambda *a, **k: calls.append(a) or DIAG)
    job, page = _run(client)
    assert job.error is None and calls == []
    assert "Why PubMed found nothing" not in page


def test_explainer_called_when_esearch_returned_no_ids(find_env):
    client, store, mp, pm = find_env
    calls = []

    def no_ids(*a, audit=None, **k):
        audit["requested_ids"] = []
        return []

    mp.setattr(pm, "search_pubmed", no_ids)
    mp.setattr(pubmed_diagnose, "explain_zero_hits", lambda *a, **k: calls.append(a) or DIAG)
    job, page = _run(client)
    assert job.error is None and len(calls) == 1
    assert "Why PubMed found nothing" in page


def test_diagnostics_stay_out_of_lineage_and_checkpoint_counts(find_env):
    _, store, mp, _ = find_env
    mp.setattr(pubmed_diagnose, "explain_zero_hits", lambda *a, **k: DIAG)
    from living_evidence.tools.state.io import load_state
    from living_evidence.webapp.routes import stages
    result = stages._run_find({"citation_verify_cmd": ["true"]}, store.parent / "config.json",
                              store, "q", 5, "", "", "", databases=["pubmed"])
    assert result["diagnostics"] == {"pubmed": DIAG}  # the job payload still carries it
    state = load_state(store)
    runs = [e for e in state.lineage if e.kind == "run"]
    assert runs and all("diagnostics" not in e.detail for e in runs)
    assert "Canned explanation" not in json.dumps([e.model_dump() for e in state.lineage])
    cps = [c for c in state.checkpoints if c.phase == "find"]
    assert cps and all("diagnostics" not in c.counts for c in cps)
