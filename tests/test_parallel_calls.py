"""Model calls made at the same time: how many one server gets, what happens when it asks
for a pause, and that the budget, the spend and the progress stay right. Offline."""
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from living_evidence.agent import model_call, openrouter_judge
from living_evidence.agent.json_chat import JsonChat
from living_evidence.agent.model_call import send_chat
from living_evidence.tools.config import config_warnings
from living_evidence.tools.cost.meter import BudgetExceeded, CostMeter, RunCancelled, metering, metering_in_context
from living_evidence.tools.model_servers import ModelServerError, model_access, read_servers
from living_evidence.tools.parallel import side_by_side, workers_in
from tests.fake_models import FakeModels
from tests.test_model_servers import A, B, CAMPUS, SERVERS

LAB = {"base_url": "https://lab.example.org/v1", "models": ["demo-8b"], "max_parallel": 2}
ASK = [{"role": "system", "content": "s"}, {"role": "user", "content": "Paper text:\nnothing"}]


def _servers(**campus):
    return {"openrouter_api_key": "or", "model_servers": {"campus": {**CAMPUS, **campus}, "lab": LAB}}


def _access(cfg):
    return model_access(cfg, [])


def _call(access, model, **more):
    return send_chat(openrouter_judge._default_post, access, {"model": model, "messages": ASK, **more})


def _together(work, count):
    """Every result, or the error, of `count` calls started at the same moment."""
    ready = threading.Barrier(count)

    def one(number):
        ready.wait()
        try:
            return work(number)
        except BaseException as exc:
            return exc
    with ThreadPoolExecutor(count) as pool:
        return list(pool.map(one, range(count)))


# ---- how many calls one server gets ------------------------------------------------------

def test_a_server_never_has_more_calls_than_its_max_parallel(monkeypatch):
    models = FakeModels(delay=0.03).install(monkeypatch)
    access = _access({**_servers(max_parallel=3), "openrouter_max_parallel": 5})
    asked = [A, B, "demo-8b", "x/other"] * 8
    results = _together(lambda i: _call(access, asked[i]), len(asked))
    assert all(isinstance(r, bytes) for r in results)
    assert models.most == {"llm.example.org": 3, "lab.example.org": 2, "openrouter.ai": 5}


def test_two_runs_share_the_places_of_one_server(monkeypatch):
    models = FakeModels(delay=0.03).install(monkeypatch)
    runs = [_access(_servers(max_parallel=2)) for _ in range(2)]
    _together(lambda i: _call(runs[i % 2], A), 10)
    assert models.most["llm.example.org"] == 2


def test_four_at_once_unless_the_settings_say_otherwise(monkeypatch):
    assert read_servers(SERVERS)[0][0].max_parallel == 4
    models = FakeModels(delay=0.03).install(monkeypatch)
    _together(lambda i: _call(_access(_servers()), [A, "x/other"][i % 2]), 16)
    assert models.most == {"llm.example.org": 4, "openrouter.ai": 4}


def test_a_failed_call_gives_its_place_back(monkeypatch):
    models = FakeModels(delay=0.0, on_call=lambda n: (_ for _ in ()).throw(OSError("down")) if n <= 3 else None)
    models.install(monkeypatch)
    access = _access(_servers(max_parallel=1))
    results = [_together(lambda i: _call(access, A), 1)[0] for _ in range(4)]
    assert [type(r).__name__ for r in results] == ["OSError"] * 3 + ["bytes"]


# ---- a server that asks for a pause ------------------------------------------------------

@pytest.mark.parametrize("model, server", [(A, "llm.example.org"), ("x/other", "openrouter.ai")])
def test_a_retry_after_holds_back_every_worker_on_that_server(monkeypatch, model, server):
    monkeypatch.setattr(model_call, "WAITS", (0.01,) * 5)
    models = FakeModels(delay=0.02).install(monkeypatch)
    models.busy = [(server, {"Retry-After": "0.4"})]
    access = _access({**_servers(max_parallel=2), "openrouter_max_parallel": 2})

    def ask(_number):
        for _attempt in range(2):                # what every client does after an error
            try:
                return _call(access, model)
            except OSError as exc:
                error = exc
        raise error
    results = _together(ask, 6)
    assert all(isinstance(r, bytes) for r in results)
    refused = next(end for _s, _start, end, kind in models.log if kind == "429")
    during = [start for _s, start, _e, kind in models.log if refused + 0.005 < start < refused + 0.38]
    after = [start for _s, start, _e, kind in models.log if start >= refused + 0.38]
    assert during == [] and len(after) >= 4


def test_a_429_without_a_time_holds_back_the_others_too_and_no_other_server(monkeypatch):
    monkeypatch.setattr(model_call, "WAITS", (0.3,) * 5)
    models = FakeModels(delay=0.0).install(monkeypatch)
    models.busy = [("llm.example.org", {})]
    access = _access(_servers())
    first = threading.Thread(target=_call, args=(access, A))
    first.start()
    while not models.calls:
        time.sleep(0.005)
    started = time.monotonic()
    _call(access, "demo-8b")                     # another server: not held back
    assert time.monotonic() - started < 0.2
    _call(access, B)                             # the same server, from another worker
    assert time.monotonic() - started > 0.2
    first.join()


def test_a_cancel_ends_the_wait_for_a_place_and_the_wait_after_a_429(monkeypatch):
    release = threading.Event()
    models = FakeModels(on_call=lambda n: release.wait(5) if n == 2 else None).install(monkeypatch)
    models.busy = [("lab.example.org", {"Retry-After": "30"})]
    access, meter = _access(_servers(max_parallel=1)), CostMeter()
    with metering(meter), ThreadPoolExecutor(3) as pool:
        resting = pool.submit(_call, access, "demo-8b")
        while models.calls < 1:
            time.sleep(0.005)
        sent = pool.submit(_call, access, A)
        while not models.now["llm.example.org"]:
            time.sleep(0.005)
        waiting = pool.submit(_call, access, B)
        time.sleep(0.05)
        started = time.monotonic()
        meter.cancel()
        for stopped in (waiting, resting):
            with pytest.raises(RunCancelled):
                stopped.result(timeout=3)
        assert time.monotonic() - started < 2
        release.set()
        assert isinstance(sent.result(timeout=3), bytes)     # already sent: finished and counted
    assert meter.calls == 1 and models.calls == 2


# ---- the budget --------------------------------------------------------------------------

PRICED = {A: (0.0, 1000.0)}                      # a dollar for 1,000 tokens written


def _priced(cap):
    return CostMeter(cap_usd=cap, prices=PRICED)


def _body(tokens):
    return json.dumps({"model": A, "max_tokens": tokens}).encode()


def _reply(cost):
    return json.dumps({"model": A, "usage": {"prompt_tokens": 1, "completion_tokens": 1, "cost": cost}}).encode()


def test_a_call_waits_when_the_money_left_is_spoken_for():
    meter, order = _priced(1.0), []

    def run(name, end):
        with meter.call(_body(400)):             # about $0.40 each
            order.append(name)
            end.wait(5)
            meter.record(_body(400), _reply(0.4))
    ends = [threading.Event() for _ in range(3)]
    threads = [threading.Thread(target=run, args=(i, ends[i])) for i in range(3)]
    for number, thread in enumerate(threads):
        thread.start()
        time.sleep(0.05)
    assert order == [0, 1] and meter.in_flight == 2      # $0.80 spoken for, $0.20 is not enough
    ends[0].set()
    time.sleep(0.05)
    assert order == [0, 1]                       # $0.40 spent and $0.40 on its way: still not enough
    ends[1].set()
    time.sleep(0.05)
    assert order == [0, 1, 2]                    # nothing on its way: there is money left, as with one worker
    ends[2].set()
    for thread in threads:
        thread.join()
    assert meter.in_flight == 0 and meter.spent_usd == pytest.approx(1.2)
    with pytest.raises(BudgetExceeded):
        with meter.call(_body(1)):
            pass


def test_what_a_call_costs_is_learned_from_the_calls_before_it():
    meter = _priced(10.0)
    with meter.call(_body(1)):
        meter.record(_body(1), _reply(4.0))      # far more than its size says

    def third():
        with meter.call(_body(1)):
            return "sent"
    with ThreadPoolExecutor(1) as pool:
        with meter.call(_body(1)):
            held = pool.submit(third)
            time.sleep(0.05)
            assert meter.in_flight == 1 and not held.done()      # $4 spent, $4 expected, $4 more is too much
        assert held.result(timeout=2) == "sent"


@pytest.mark.parametrize("cap", [0.5, 1.0, 3.0])
def test_a_run_goes_over_by_no_more_than_the_calls_in_flight(monkeypatch, cap):
    models = FakeModels(delay=0.005, cost=0.13).install(monkeypatch)
    access, meter = _access({"openrouter_api_key": "or", "openrouter_max_parallel": 4}), CostMeter(cap)
    with metering_in_context(meter), pytest.raises(BudgetExceeded):
        with side_by_side(lambda _i: _call(access, "x/other"), range(80), 4) as answers:
            list(answers)
    assert cap <= meter.spent_usd < cap + 4 * 0.13
    assert meter.spent_usd == pytest.approx(models.calls * 0.13)


def test_a_call_that_cannot_be_priced_stops_every_worker(monkeypatch):
    models = FakeModels(delay=0.01).install(monkeypatch)          # no cost in the reply, no price known
    access, meter = _access({"openrouter_api_key": "or"}), CostMeter(5.0)
    with metering_in_context(meter), pytest.raises(BudgetExceeded, match="no price is known"):
        with side_by_side(lambda _i: _call(access, "x/other"), range(60), 4) as answers:
            list(answers)
    assert models.calls <= 4


def test_after_such_a_call_the_next_one_of_any_worker_is_refused():
    meter = CostMeter(cap_usd=5.0)
    unpriced = json.dumps({"model": A, "usage": {"prompt_tokens": 9, "completion_tokens": 9}}).encode()
    with pytest.raises(BudgetExceeded):
        with meter.call(_body(1)):
            meter.record(_body(1), unpriced)
    for _worker in range(2):
        with pytest.raises(BudgetExceeded, match="no price is known"):
            with meter.call(_body(1)):
                raise AssertionError("sent")
    assert meter.in_flight == 0


# ---- records written from several threads ------------------------------------------------

def test_the_meter_counts_every_call(monkeypatch):
    FakeModels(cost=0.01).install(monkeypatch)
    access, meter = _access({"openrouter_api_key": "or", "openrouter_max_parallel": 16}), CostMeter(100.0)
    with metering(meter):
        _together(lambda i: [_call(access, "x/other") for _ in range(25)], 16)
    assert meter.calls == 400 and meter.spent_usd == pytest.approx(4.0) and meter.in_flight == 0


def test_progress_from_several_threads_is_always_a_whole_file(tmp_path, capsys):
    from living_evidence.tools.progress import make_emitter
    emit, broken, done = make_emitter(tmp_path), [], threading.Event()

    def read():
        while not done.is_set():
            try:
                json.loads((tmp_path / ".progress.json").read_text(encoding="utf-8"))
            except FileNotFoundError:
                pass
            except ValueError as exc:
                broken.append(exc)
    reader = threading.Thread(target=read)
    reader.start()
    _together(lambda t: [emit({"phase": "extract", "i": i, "n": 50, "item": f"{t}"}) for i in range(1, 51)], 8)
    done.set()
    reader.join()
    lines = capsys.readouterr().err.splitlines()
    assert broken == [] and len(lines) == 400 and all(line.startswith("extract: ") for line in lines)
    assert [p.name for p in tmp_path.iterdir()] == [".progress.json"]


def test_spend_added_at_the_same_time_is_all_kept(tmp_path):
    from living_evidence.tools.cost.session import add_spend
    from living_evidence.tools.state.io import load_state, save_state
    from living_evidence.tools.state.ledger import new_state
    save_state(new_state("p", now="2026-01-01T00:00:00+00:00"), tmp_path)
    errors = _together(lambda t: [add_spend(tmp_path, ("extract", "find")[t % 2], 0.01) for _ in range(10)], 8)
    assert not [e for e in errors if isinstance(e, BaseException)]
    assert load_state(tmp_path).spend_usd == {"extract": pytest.approx(0.4), "find": pytest.approx(0.4)}


def test_a_question_two_workers_ask_at_once_is_paid_for_once(monkeypatch, tmp_path):
    models = FakeModels(delay=0.03).install(monkeypatch)
    monkeypatch.setattr(FakeModels, "answer", staticmethod(lambda _s, _u: {"a": 1}))
    chat = JsonChat(_access({"openrouter_api_key": "or"}), cache_path=tmp_path / "c.jsonl")
    replies = _together(lambda _i: chat.ask("x/other", "s", "u", "v1"), 4)
    assert models.calls == chat.calls == 1 and all(r.ok and r.json == {"a": 1} for r in replies)


# ---- the helper the steps use ------------------------------------------------------------

def test_one_worker_works_on_this_thread_only_when_asked():
    done = []
    with side_by_side(lambda i: done.append((i, threading.current_thread())) or i * 2, range(3), 1) as results:
        assert done == [] and next(results) == 0 and [i for i, _t in done] == [0]
        assert list(results) == [2, 4]
    assert {t for _i, t in done} == {threading.current_thread()}


def test_results_come_in_the_order_of_the_items():
    with side_by_side(lambda i: time.sleep(0.02 * (5 - i)) or i, range(5), 5) as results:
        assert list(results) == [0, 1, 2, 3, 4]


def test_nothing_new_starts_after_an_error_and_what_runs_is_finished():
    started, finished = [], []

    def work(i):
        started.append(i)
        time.sleep(0.01 if i == 2 else 0.05)
        if i == 2:
            raise ValueError("two")
        finished.append(i)
        return i
    with pytest.raises(ValueError, match="two"):
        with side_by_side(work, range(50), 4) as results:
            list(results)
    assert sorted(started) == [0, 1, 2, 3] and sorted(finished) == [0, 1, 3]


def test_leaving_early_waits_for_what_runs():
    finished = []
    with pytest.raises(KeyError):
        with side_by_side(lambda i: time.sleep(0.03) or finished.append(i), range(20), 3):
            time.sleep(0.01)
            raise KeyError("the page was told to stop")
    assert sorted(finished) == [0, 1, 2]


def test_control_c_stops_the_calls_of_the_workers():
    meter = CostMeter()
    with metering(meter), pytest.raises(KeyboardInterrupt):
        with side_by_side(lambda i: time.sleep(0.01), range(4), 2):
            raise KeyboardInterrupt
    assert meter.cancelled


# ---- the settings ------------------------------------------------------------------------

def test_workers_are_read_from_each_steps_own_block():
    cfg = {"extract": {"workers": 6}, "relevance_judge": {"workers": 5}, "fidelity_judge": {"workers": 4},
           "synthesis": {"code": {"workers": 3}, "label": {"workers": 2}}}
    assert [workers_in(cfg, step) for step in ("extract", "find", "fidelity", "code", "label")] == [6, 5, 4, 3, 2]


def test_without_a_setting_every_step_works_as_before():
    assert [workers_in({}, step) for step in ("extract", "find", "fidelity")] == [1, 1, 1]
    assert [workers_in({}, step) for step in ("code", "label")] == [8, 8]      # these two always did


def _warnings(tmp_path, cfg):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return config_warnings(path)


def test_the_settings_are_known(tmp_path):
    assert _warnings(tmp_path, {
        "openrouter_max_parallel": 6, "extract": {"workers": 4}, "relevance_judge": {"workers": 4},
        "fidelity_judge": {"workers": 4}, "synthesis": {"code": {"workers": 4}, "label": {"workers": 4}},
        "model_servers": {"campus": {**CAMPUS, "max_parallel": 2}}}) == []


@pytest.mark.parametrize("wrong", [0, -1, "4", 2.5, True, None])
def test_a_number_of_workers_that_is_none_is_reported_and_one_is_used(tmp_path, wrong):
    cfg = {"extract": {"workers": wrong}}
    (line,) = _warnings(tmp_path, cfg)
    assert "extract.workers" in line and "whole number" in line and workers_in(cfg, "extract") == 1


@pytest.mark.parametrize("wrong", [0, -1, "4", 2.5, True, None])
@pytest.mark.parametrize("cfg, name", [
    (lambda v: {"openrouter_max_parallel": v}, "openrouter_max_parallel"),
    (lambda v: {"model_servers": {"campus": {**CAMPUS, "max_parallel": v}}}, "model_servers.campus.max_parallel")])
def test_a_wrong_max_parallel_stops_a_run(tmp_path, wrong, cfg, name):
    cfg = {"openrouter_api_key": "k", **cfg(wrong)}
    (line,) = _warnings(tmp_path, cfg)
    assert line.startswith(name) and "whole number" in line
    with pytest.raises(ModelServerError, match=name):
        model_access(cfg, [A])
