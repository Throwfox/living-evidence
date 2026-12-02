"""Background runs: one per project, polled progress, cancel, and the project budget.

The registry tests are adapted from the lit-search-embase-wos branch, where the
runner was written; that branch is unchanged."""
import json
import threading

import pytest

from living_evidence.tools.cost.meter import metered_send
from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import new_state
from living_evidence.webapp.jobs import BudgetUsedUp, JobBusy, JobRegistry

NOW = "2026-12-02T00:00:00+00:00"


def _project(tmp_path, name="demo", budget=None, spent=None):
    store = tmp_path / name
    store.mkdir()
    state = new_state(str(store), now=NOW)
    state.budget_usd = budget
    state.spend_usd = dict(spent or {})
    save_state(state, store)
    return store


def _paid_call(cost):
    """One model call through the active meter, costing `cost` dollars."""
    def send(url, headers, body):
        return json.dumps({"choices": [], "usage": {"cost": cost, "prompt_tokens": 1,
                                                    "completion_tokens": 1}}).encode()
    return metered_send(send, "https://example.invalid", {}, b"{}")


# ---- registry (from lit-search-embase-wos) ---------------------------------------

def test_registry_refuses_a_second_job_for_the_same_store(tmp_path):
    jobs, release = JobRegistry(), threading.Event()
    demo, other = _project(tmp_path), _project(tmp_path, "other")
    jobs.start("demo", "extract", demo, lambda control: release.wait(10) and {"ok": 1})
    with pytest.raises(JobBusy) as busy:
        jobs.start("demo", "find", demo, lambda control: {})
    assert busy.value.job.stage == "extract"
    jobs.start("other", "find", other, lambda control: {"n": 1})   # other stores unaffected
    release.set()
    assert jobs.wait("demo").result == {"ok": 1}
    assert jobs.wait("other").result == {"n": 1}


def test_registry_captures_errors_and_frees_the_store(tmp_path):
    jobs, demo = JobRegistry(), _project(tmp_path)

    def boom(control):
        raise RuntimeError("judge exploded")

    jobs.start("demo", "extract", demo, boom)
    job = jobs.wait("demo")
    assert job.done and job.result is None and "judge exploded" in job.error
    assert jobs.running("demo") is None
    jobs.start("demo", "extract", demo, lambda control: {})       # store is free again
    assert jobs.wait("demo").error is None


# ---- cancel ----------------------------------------------------------------------

def test_cancel_stops_at_the_next_model_call_and_keeps_the_spend(tmp_path):
    jobs, demo = JobRegistry(), _project(tmp_path)
    first_done, carry_on = threading.Event(), threading.Event()

    def run(control):
        _paid_call(0.01)
        first_done.set()
        assert carry_on.wait(10)
        _paid_call(0.01)                 # cancelled before this one is sent
        return {"never": True}

    jobs.start("demo", "code", demo, run)
    assert first_done.wait(10)
    assert jobs.cancel("demo") is True
    carry_on.set()
    job = jobs.wait("demo")
    assert job.stopped == "cancelled" and job.result is None and job.error is None
    assert job.spent_usd == pytest.approx(0.01)
    assert load_state(demo).spend_usd["code"] == pytest.approx(0.01)
    assert jobs.cancel("demo") is False                          # nothing left to cancel


def test_cancel_stops_a_step_with_no_model_calls_at_its_next_progress_frame(tmp_path):
    jobs, demo = JobRegistry(), _project(tmp_path)
    started, carry_on, frames = threading.Event(), threading.Event(), []

    def run(control):
        control.on_progress({"phase": "fulltext", "i": 1, "n": 3})
        started.set()
        assert carry_on.wait(10)
        control.on_progress({"phase": "fulltext", "i": 2, "n": 3})
        frames.append("not reached")
        return {}

    jobs.start("demo", "fulltext", demo, run)
    assert started.wait(10)
    jobs.cancel("demo")
    carry_on.set()
    assert jobs.wait("demo").stopped == "cancelled" and frames == []


def test_progress_is_written_for_the_page_to_read(tmp_path):
    jobs, demo = JobRegistry(), _project(tmp_path)
    jobs.start("demo", "label", demo,
               lambda control: control.on_progress({"phase": "label", "i": 2, "n": 4}) or {})
    jobs.wait("demo")
    frame = json.loads((demo / ".progress.json").read_text(encoding="utf-8"))
    assert frame["phase"] == "label" and frame["done"] is True


# ---- budget ----------------------------------------------------------------------

def test_a_used_up_budget_refuses_to_start(tmp_path):
    jobs = JobRegistry()
    demo = _project(tmp_path, budget=1.0, spent={"extract": 1.0})
    with pytest.raises(BudgetUsedUp) as refused:
        jobs.start("demo", "code", demo, lambda control: {})
    assert "$1.00" in str(refused.value) and jobs.get("demo") is None


def test_reaching_the_budget_ends_the_run_with_a_budget_stop(tmp_path):
    jobs = JobRegistry()
    demo = _project(tmp_path, budget=1.0, spent={"extract": 0.99})

    def run(control):
        for _ in range(5):
            _paid_call(0.01)
        return {"never": True}

    jobs.start("demo", "label", demo, run)
    job = jobs.wait("demo")
    assert job.stopped == "budget" and job.result is None
    assert "cost cap reached" in job.error
    assert load_state(demo).spend_usd["label"] == pytest.approx(0.01)
    with pytest.raises(BudgetUsedUp):
        jobs.start("demo", "label", demo, lambda control: {})


def test_a_run_with_no_project_budget_is_not_capped_but_its_spend_is_kept(tmp_path):
    jobs, demo = JobRegistry(), _project(tmp_path)
    jobs.start("demo", "find", demo, lambda control: [_paid_call(0.02) for _ in range(3)] and {})
    job = jobs.wait("demo")
    assert job.stopped is None and job.spent_usd == pytest.approx(0.06)
    assert load_state(demo).spend_usd["find"] == pytest.approx(0.06)


def test_the_app_has_one_job_registry(app_client):
    client, _, _ = app_client
    assert isinstance(client.app.state.jobs, JobRegistry)


def test_a_free_run_is_not_refused_for_budget_and_cannot_spend(tmp_path):
    from living_evidence.tools.cost.meter import metered_send
    from living_evidence.tools.state.io import save_state
    from living_evidence.tools.state.ledger import new_state
    store = tmp_path / "p"
    store.mkdir()
    state = new_state(str(store), now="2026-12-02T00:00:00+00:00")
    state.budget_usd, state.spend_usd = 1.0, {"label": 1.0}          # used up
    save_state(state, store)
    sent = []

    def run(control):
        metered_send(lambda u, h, b: sent.append(u) or b'{"usage": {"cost": 0.01}}', "u", {}, b"{}")

    registry = JobRegistry()
    registry.start("p", "synthesize", store, run, paid=False)
    job = registry.wait("p")
    assert sent == [] and job.spent_usd == 0
