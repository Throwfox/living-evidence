"""The pipeline as the web app shows it: steps in order, estimates, statuses, plain summaries."""
import json
import time

import pytest

from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import (
    PhaseState, PhaseStatus, Picos, Protocol, new_state,
)
from living_evidence.webapp import pipeline
from living_evidence.webapp.jobs import Job

NOW = "2026-12-02T00:00:00+00:00"


def _job(stage, *, result=None, error=None, stopped=None, spent=0.0):
    return Job(slug="p", stage=stage, started=time.time() - 75, done=True, finished=time.time(),
               result=result, error=error, stopped=stopped, spent_usd=spent)


def test_steps_are_in_pipeline_order():
    assert [step.key for step in pipeline.STEPS] == [
        "protocol", "find", "fulltext", "extract", "fidelity", "code", "label",
        "synthesize", "dashboard"]
    paid = {step.key for step in pipeline.STEPS if step.paid}
    assert paid == {"find", "extract", "fidelity", "code", "label"}


@pytest.mark.parametrize("stage", ["find", "fidelity"])
def test_find_and_fidelity_say_a_rerun_pays_again_when_cancelled(stage):
    assert pipeline.STEP_BY_KEY[stage].restarts_on_rerun
    for stopped in ("cancelled", "budget"):
        text = pipeline.summary(stage, _job(stage, stopped=stopped, spent=0.42,
                                            error="cost cap reached" if stopped == "budget" else None))
        assert "starts over and pays again" in text and "$0.42" in text


@pytest.mark.parametrize("stage", ["extract", "code", "label"])
def test_extract_code_and_label_say_work_is_kept_when_cancelled(stage):
    text = pipeline.summary(stage, _job(stage, stopped="cancelled", spent=0.1))
    assert "Finished work is kept" in text and "pays again" not in text


def test_success_and_failure_summaries_are_plain():
    found = pipeline.summary("find", _job("find", spent=0.11, result={
        "accepted": 11, "rejected": 13, "queued": 0, "total": 24}))
    assert found == ("Screened 24 records: 11 accepted, 13 rejected, 0 waiting for a "
                     "citation check. Cost $0.11.")
    failed = pipeline.summary("code", _job("code", error="StepError: no vocabulary index"))
    assert failed.startswith("Did not finish: ") and "no vocabulary index" in failed


def _store(tmp_path):
    from tests.test_synthesis_run import _Store
    s = _Store(tmp_path / "store")
    s.study("s_1")
    s.finding("c_1", "s_1", value=0.8, ci=(0.6, 0.95), label={})
    state = new_state(str(s.root), now=NOW)
    state.protocol = Protocol(research_question="q", picos=Picos(population="adults"),
                              scope_string="GLP-1 RA and cancer")
    for phase in ("find", "extract"):
        state.phases[phase] = PhaseState(status=PhaseStatus.done, last_run=NOW)
    save_state(state, s.root)
    return s.root


def test_step_status_follows_the_store(tmp_path):
    store = _store(tmp_path)
    for path in (store / "estimate_labels").glob("*.json"):
        path.unlink()
    state = load_state(store)
    status = {step.key: pipeline.step_status(step.key, store, state) for step in pipeline.STEPS}
    assert status["protocol"] == "done" and status["find"] == "done"
    assert status["fulltext"] == "done" and status["extract"] == "done"
    assert status["fidelity"] == "to run"
    assert status["code"] == "done" and status["label"] == "to run"
    assert status["synthesize"] == "waiting" and status["dashboard"] == "waiting"
    assert pipeline.next_step(store, state) == "fidelity"


def test_an_out_of_date_synthesis_is_reported(tmp_path):
    from living_evidence.tools.dashboard.build import build_dashboard
    from living_evidence.tools.synthesis.profile import load_profile
    from living_evidence.tools.synthesis.synthesize import run_synthesis
    from tests.test_synthesis_run import VOCAB
    store = _store(tmp_path)
    run_synthesis(store, load_profile(), VOCAB)
    build_dashboard(store)
    assert pipeline.synthesis_current(store) is True
    assert pipeline.step_status("synthesize", store, load_state(store)) == "done"
    claim = store / "claims" / "c_1.json"
    data = json.loads(claim.read_text(encoding="utf-8"))
    data["finding"]["value"] = 0.5
    claim.write_text(json.dumps(data), encoding="utf-8")
    assert pipeline.synthesis_current(store) is False
    assert pipeline.step_status("synthesize", store, load_state(store)) == "out of date"
    assert pipeline.next_step(store, load_state(store)) == "fidelity"   # earlier steps first


def test_a_paid_step_has_an_estimate_and_a_free_step_has_none(tmp_path, monkeypatch):
    from living_evidence.tools.schema import steps
    store = _store(tmp_path)
    monkeypatch.setattr(steps, "label_step", lambda store, cfg, **kw: {
        "dry_run": True, "to_label": 3, "planned_calls": {"reviewer": 6, "judge_estimated": 1},
        "estimated_cost_usd": {"expected": 0.0042, "high": 0.0063}})
    estimate = pipeline.estimate("label", store, {}, tmp_path / "config.json")
    assert estimate["expected"] == 0.0042 and estimate["high"] == 0.0063
    assert estimate["calls"] == 7 and estimate["remaining_budget"] is None
    assert pipeline.estimate("synthesize", store, {}, tmp_path / "config.json") is None


def test_the_extract_estimate_says_what_missing_full_text_could_add(tmp_path, monkeypatch):
    from living_evidence.tools.schema import steps
    store = _store(tmp_path)
    monkeypatch.setattr(steps, "extract_step", lambda store, cfg, **kw: {
        "dry_run": True, "chunks_to_send": 0, "no_local_fulltext": 4,
        "planned_calls": {"extractor_a": 0}, "estimated_cost_usd": {"expected": 0.0, "high": 0.0},
        "models": {"extractor_a": "anthropic/claude-haiku-4.5", "extractor_b": "google/gemini-3-flash-preview",
                   "judge": "anthropic/claude-sonnet-4.6", "verifier_a": "anthropic/claude-haiku-4.5",
                   "verifier_b": "google/gemini-3-flash-preview", "verify_judge": "anthropic/claude-sonnet-4.6"},
        "summary": "No extraction calls would be made."})
    estimate = pipeline.estimate("extract", store, {}, tmp_path / "config.json")
    assert estimate["missing_fulltext"] == 4
    assert estimate["if_all_found"]["expected"] > 0
    assert estimate["nothing_to_do"] is False          # a run could still find full text online
