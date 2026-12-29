"""The synthesis steps live in one module shared by the command line and the web app."""
import inspect

from living_evidence.tools.schema import cli, steps


def test_the_cli_and_the_web_app_share_one_implementation():
    for name in ("code_step", "label_step", "synthesize_step", "profile_for",
                 "create_dashboard_checkpoint", "StepError"):
        assert hasattr(steps, name), name
    for old in ("_code_step", "_label_step", "_synthesize_step", "_profile_for", "_StepError"):
        assert not hasattr(cli, old), old


def test_the_paid_steps_report_progress():
    for step in (steps.code_step, steps.label_step):
        assert "on_progress" in inspect.signature(step).parameters


# --- find, full text, extract and fidelity as shared steps -------------------------

import json  # noqa: E402

import pytest  # noqa: E402

from living_evidence.tools.schema.cli import main  # noqa: E402
from living_evidence.tools.state.io import load_state  # noqa: E402
from tests.test_completeness_check import add_claim, needs_a_model
from tests.test_cli_extract_budget import project  # noqa: E402,F401  (fixture)


def test_the_extract_dry_run_matches_the_command_line(project, capsys):
    store, cfg = project
    assert main(["extract", "--store", str(store), "--config", str(cfg), "--dry-run"]) == 0
    cli_plan = json.loads(capsys.readouterr().out)
    shared = steps.extract_step(store, json.loads(cfg.read_text()), dry_run=True)
    for key in ("models", "planned_calls", "estimated_cost_usd", "chunks_to_send"):
        assert shared[key] == cli_plan[key], key


def test_the_extract_step_records_its_phase_and_a_checkpoint(project, monkeypatch):
    import living_evidence.tools.pipeline.extract_run as er
    store, cfg = project
    monkeypatch.setattr(er, "run_extract", lambda *a, **kw: {
        "studies_extracted": 1, "claims": 2, "flagged_claims": 0, "needs_fulltext": []})
    result = steps.extract_step(store, json.loads(cfg.read_text()))
    state = load_state(store)
    assert result["claims"] == 2 and state.phases["extract"].status.value == "done"
    assert any(item.phase == "extract" for item in state.checkpoints)


def test_a_paid_step_without_a_key_is_refused_before_it_starts(project):
    store, _ = project
    with pytest.raises(steps.StepError, match="openrouter_api_key"):
        steps.extract_step(store, {})
    # Code compares the numbers; only what it cannot settle needs a model.
    assert steps.fidelity_step(store, {})["asked"] == 0
    add_claim(store, "c_1", "s_1")
    needs_a_model(store)
    with pytest.raises(steps.StepError, match="openrouter_api_key"):
        steps.fidelity_step(store, {})


def test_the_find_estimate_counts_records_for_free(project, monkeypatch):
    import living_evidence.tools.sources.pubmed as pubmed
    store, cfg = project
    asked = []
    monkeypatch.setattr(pubmed, "count_pubmed",
                        lambda query, **kw: asked.append((query, kw.get("mindate"))) or 24)
    estimate = steps.find_estimate(store, json.loads(cfg.read_text()), query="glp-1 AND fracture",
                                   mindate="2026-07-01")
    assert asked == [("glp-1 AND fracture", "2026-07-01")]
    assert estimate["records"] == 24 and estimate["expected"] > 0
    assert estimate["query"] == "glp-1 AND fracture"


def test_the_find_step_searches_screens_and_keeps_the_query(project, monkeypatch):
    import living_evidence.tools.digest.gate as gate
    import living_evidence.tools.pipeline.find_digest as fd
    import living_evidence.tools.sources.pubmed as pubmed
    from living_evidence.tools.state.io import save_state
    from living_evidence.tools.state.ledger import Picos, Protocol
    store, cfg = project
    state = load_state(store)
    state.protocol = Protocol(research_question="q", picos=Picos(population="adults"),
                              scope_string="GLP-1 RA and fracture")
    save_state(state, store)
    monkeypatch.setattr(gate, "preflight_gate", lambda setup: None)
    monkeypatch.setattr(pubmed, "search_pubmed", lambda query, **kw: [])
    seen = {}

    def run_find_digest(records, trials, **kw):
        seen.update(kw)
        return {"accepted": 3, "queued": 0, "rejected": 2, "total": 5, "trials": 0}

    monkeypatch.setattr(fd, "run_find_digest", run_find_digest)
    frames = []
    result = steps.find_step(store, {}, cfg, query="glp-1 AND fracture", retmax=50,
                             on_progress=frames.append)
    state = load_state(store)
    assert result["accepted"] == 3 and seen["query"] == "glp-1 AND fracture"
    assert seen["on_progress"] == frames.append          # screening reports its progress
    assert state.query == "glp-1 AND fracture" and state.phases["find"].status.value == "done"


def test_the_completeness_estimate_is_one_call_per_study_a_model_is_asked_about(project):
    store, cfg = project
    assert steps.fidelity_estimate(store, json.loads(cfg.read_text()))["calls"] == 0          # no study has findings yet
    add_claim(store, "c_1", "s_1")
    needs_a_model(store)
    assert steps.fidelity_estimate(store, json.loads(cfg.read_text()))["calls"] == 1


# --- the search a new Find or a Refresh starts from -------------------------------

def record_find_run(store, query, started_at, *, run_id=None, fixed_pmids=False):
    """Write a find run's audit as find_digest does: a manifest and a retrieval ledger."""
    from pathlib import Path
    stamp = started_at[:19].replace("-", "").replace(":", "")
    run = Path(store) / "_audit" / "runs" / (run_id or f"find-{stamp}Z-0000abcd")
    run.mkdir(parents=True)
    (run / "manifest.json").write_text(json.dumps(
        {"run_id": run.name, "phase": "find", "started_at": started_at}), encoding="utf-8")
    ledger = ({"source": "pubmed", "mode": "fixed_pmids", "requested_ids": ["1", "2"]}
              if fixed_pmids else {"source": "pubmed", "query": query, "requested_ids": ["1"]})
    (run / "retrieval-ledger.json").write_text(json.dumps(ledger), encoding="utf-8")
    return run


def _searchable(tmp_path, query="a project label"):
    from living_evidence.tools.state.io import save_state
    from living_evidence.tools.state.ledger import Picos, Protocol, new_state
    store = tmp_path / "store"
    store.mkdir(parents=True)
    state = new_state(str(store), now="2026-12-02T00:00:00+00:00", query=query)
    state.protocol = Protocol(research_question="q", picos=Picos(population="adults"),
                              scope_string="the protocol scope")
    save_state(state, store)
    return store


def test_the_search_on_record_is_the_last_search_run_in_the_project(tmp_path):
    store = _searchable(tmp_path)
    record_find_run(store, "old search", "2026-11-01T09:00:00+00:00")
    record_find_run(store, '("GLP-1"[tiab]) AND fracture*[tiab]', "2026-12-02T14:39:40+00:00")
    record_find_run(store, None, "2026-12-03T08:00:00+00:00", fixed_pmids=True)  # a PMID list
    assert steps.search_on_record(store) == {
        "query": '("GLP-1"[tiab]) AND fracture*[tiab]', "source": "last_run", "date": "2026-12-02"}
    # A refresh (command line or web app) continues that search, not the project's label.
    assert steps._search_query(store, None) == '("GLP-1"[tiab]) AND fracture*[tiab]'
    assert steps._search_query(store, "typed here") == "typed here"


def test_with_no_search_on_record_the_project_query_is_used_and_says_so(tmp_path):
    store = _searchable(tmp_path)
    assert steps.search_on_record(store) == {
        "query": "a project label", "source": "project", "date": None}
    store_without = _searchable(tmp_path / "other", query=None)
    assert steps.search_on_record(store_without)["source"] == "protocol"
