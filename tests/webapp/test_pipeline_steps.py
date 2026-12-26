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


def test_the_abstract_check_summary_names_every_verdict():
    text = pipeline.summary("fidelity", _job("fidelity", spent=0.5, result={
        "studies": 109, "supported": 16, "overclaim": 12, "unsupported": 25,
        "caveat_omitted": 56, "unjudged": 0}))
    assert text == ("Checked 109 of 109 studies: 16 supported, 56 leave out a caveat, "
                    "12 overclaimed, 25 unsupported. Cost $0.50.")


def test_the_abstract_check_summary_tells_extraction_gaps_from_claims_not_in_the_paper():
    text = pipeline.summary("fidelity", _job("fidelity", result={
        "studies": 7, "supported": 1, "not_extracted": 3, "words_only": 2, "not_in_paper": 1}))
    assert text.startswith("Checked 7 of 7 studies: 1 supported, 0 leave out a caveat, 0 overclaimed, "
                           "3 with a result that was not extracted, 2 with a result the paper gives "
                           "only in words, 1 with a result not in the paper's text, 0 unsupported.")


def test_the_abstract_check_summary_says_why_studies_were_not_checked():
    result = {"studies": 11, "supported": 2, "overclaim": 0, "unsupported": 1,
              "caveat_omitted": 1, "unjudged": 7, "no_full_text": 3, "no_findings": 1,
              "no_statement": 1, "no_answer": 2, "unreadable": 1}
    text = pipeline.summary("fidelity", _job("fidelity", spent=0.0, result=result))
    assert text == ("Checked 4 of 12 studies: 2 supported, 1 leaves out a caveat, 0 overclaimed, "
                    "1 unsupported. Not checked: 3 with no full text, 1 with full text but no "
                    "findings, 1 with no statement to check in the abstract, 2 where the model "
                    "gave no usable answer, 1 whose study file could not be read. Cost $0.00.")
    # A result without the reasons still adds up.
    plain = pipeline.summary("fidelity", _job("fidelity", result={
        "studies": 5, "supported": 3, "unjudged": 2}))
    assert "Checked 3 of 5 studies" in plain and "Not checked: 2 for a reason not recorded" in plain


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


def test_the_extract_estimate_covers_only_stored_full_text(tmp_path, monkeypatch):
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
    assert estimate["nothing_to_do"] is True           # a run does not look for full text


def test_a_study_with_every_chunk_cached_is_still_work_for_extract(tmp_path, monkeypatch):
    from living_evidence.tools.schema import steps
    store = _store(tmp_path)
    monkeypatch.setattr(steps, "extract_step", lambda store, cfg, **kw: {
        "dry_run": True, "would_extract": [{"study_id": "s_1"}], "chunks_to_send": 0,
        "planned_calls": {"verifier_a": 3}, "estimated_cost_usd": {"expected": 0.1, "high": 0.2}})
    assert pipeline.estimate("extract", store, {}, tmp_path / "c.json")["nothing_to_do"] is False


# --- statuses see new work (after a refresh, an upload, a new finding) -----------------

def _checked_store(tmp_path):
    """The store above with every step done: fidelity checked, codes and labels current."""
    store = _store(tmp_path)
    state = load_state(store)
    state.phases["fidelity"] = PhaseState(status=PhaseStatus.done, last_run=NOW)
    save_state(state, store)
    (store / "fidelity").mkdir()
    (store / "fidelity" / "map.json").write_text(json.dumps(
        {"studies": [{"study_id": "s_1"}], "counts": {}}), encoding="utf-8")
    return store


def _statuses(store):
    state = load_state(store)
    return {step.key: pipeline.step_status(step.key, store, state) for step in pipeline.STEPS}


def _new_study(store, study_id, *, retrieved_at="2026-12-03T09:00:00+00:00", fulltext=False):
    from living_evidence.tools.schema.mdio import write_node
    from living_evidence.tools.schema.models import Provenance, Study
    write_node(Study(study_id=study_id, venue_type="peer-reviewed-journal", title="New",
                     year=2026, provenance=Provenance(retrieved_at=retrieved_at)),
               store / "studies" / f"{study_id}.json")
    if fulltext:
        (store / "fulltext").mkdir(exist_ok=True)
        (store / "fulltext" / f"{study_id}.txt").write_text("Full text.", encoding="utf-8")


def test_with_every_step_done_nothing_is_to_run(tmp_path):
    store = _checked_store(tmp_path)
    assert {key: value for key, value in _statuses(store).items()
            if key not in ("synthesize", "dashboard")} == {
        "protocol": "done", "find": "done", "fulltext": "done", "extract": "done",
        "fidelity": "done", "code": "done", "label": "done"}


def test_a_new_study_with_full_text_makes_extract_to_run(tmp_path):
    store = _checked_store(tmp_path)
    _new_study(store, "s_2", fulltext=True)
    status = _statuses(store)
    assert status["fulltext"] == "done" and status["extract"] == "to run"
    assert pipeline.next_step(store, load_state(store)) == "extract"


def test_a_new_study_without_full_text_makes_full_text_to_run(tmp_path):
    store = _checked_store(tmp_path)
    _new_study(store, "s_3")                            # accepted after full text was last sought
    _new_study(store, "s_old", retrieved_at="2026-11-01T00:00:00+00:00")   # sought before
    assert _statuses(store)["fulltext"] == "to run"
    assert pipeline.next_step(store, load_state(store)) == "fulltext"


def test_a_finding_without_codes_or_label_makes_code_and_label_to_run(tmp_path):
    from tests.test_synthesis_run import _Store
    store = _checked_store(tmp_path)
    s = _Store.__new__(_Store)
    s.root = store
    s.finding("c_2", "s_1", value=0.5, ci=(0.3, 0.9))            # has codes, no label
    (store / "standard_codes" / "c_2.json").unlink()                # and now no codes either
    status = _statuses(store)
    assert status["code"] == "to run" and status["label"] == "to run"
    assert pipeline.next_step(store, load_state(store)) == "code"


def test_findings_of_a_study_with_no_fidelity_check_make_fidelity_to_run(tmp_path):
    from tests.test_synthesis_run import _Store
    store = _checked_store(tmp_path)
    s = _Store.__new__(_Store)
    s.root = store
    s.study("s_9")
    s.finding("c_9", "s_9", value=0.7, ci=(0.5, 0.9), label={})
    assert _statuses(store)["fidelity"] == "to run"


def test_an_extract_with_full_text_errors_does_not_hold_back_later_steps(tmp_path):
    store = _checked_store(tmp_path)
    state = load_state(store)
    state.phases["extract"] = PhaseState(status=PhaseStatus.blocked, last_run=NOW)
    save_state(state, store)
    status = _statuses(store)
    assert status["extract"] == "done" and status["fidelity"] == "done"
    assert status["code"] == "done" and status["label"] == "done"


# --- summaries say what was spent and what a rerun costs, whatever stopped the run -------

def test_a_failed_run_says_what_it_spent_and_whether_a_rerun_pays_again():
    find = pipeline.summary("find", _job("find", error="GateUnreachable: gate down", spent=0.42))
    assert find.startswith("Did not finish: GateUnreachable: gate down")
    assert "Spent $0.42" in find and "starts over and pays again" in find
    code = pipeline.summary("code", _job("code", error="StepError: no index", spent=0.1))
    assert "Spent $0.10" in code and "Finished work is kept" in code


def test_a_budget_stop_on_a_step_that_starts_over_does_not_say_continue():
    text = pipeline.summary("fidelity", _job("fidelity", stopped="budget", spent=0.42,
                                             error="cost cap reached"))
    assert "to continue" not in text and "run it again" in text


def test_a_stop_for_a_model_with_no_price_says_so():
    reason = ('no price is known for model acme/new-model, so the cost cap cannot be enforced; '
              'add it under "pricing" in config.json')
    text = pipeline.summary("label", _job("label", stopped="budget", spent=0.0, error=reason))
    assert "no price is known for model acme/new-model" in text
    assert "Stopped at the project budget" not in text


def test_an_estimate_carries_the_models_with_no_price(tmp_path, monkeypatch):
    from living_evidence.tools.schema import steps
    store = _store(tmp_path)
    monkeypatch.setattr(steps, "label_step", lambda store, cfg, **kw: {
        "dry_run": True, "to_label": 3, "planned_calls": {"reviewer": 6},
        "estimated_cost_usd": {"expected": 0.0042, "high": 0.0063},
        "unpriced_models": ["acme/new-model"]})
    estimate = pipeline.estimate("label", store, {}, tmp_path / "config.json")
    assert estimate["unpriced_models"] == ["acme/new-model"]


def test_the_abstract_check_estimate_does_not_count_second_calls_as_studies(tmp_path, monkeypatch):
    from living_evidence.tools.schema import steps
    from living_evidence.webapp import pipeline
    monkeypatch.setattr(steps, "fidelity_estimate", lambda store, cfg, study_ids=None: {
        "studies": 109, "calls": 136, "expected": 7.05, "high": 11.22, "unpriced_models": []})
    found = pipeline.estimate("fidelity", tmp_path, {}, tmp_path / "config.json")
    assert "each of the 109 studies" in found["detail"] and "27 second calls" in found["detail"]
    assert "136" not in found["detail"] and found["calls"] == 136
