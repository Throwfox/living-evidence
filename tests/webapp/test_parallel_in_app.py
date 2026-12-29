"""What the pages say about calls made at the same time: the settings of a run, and a
cancel while calls are still in flight."""
import json
import threading

import pytest

from living_evidence.webapp import pipeline
from tests.test_model_servers import ONLY_SERVERS
from tests.webapp.conftest import seed_store


@pytest.fixture
def client(app_client):
    client, stores_root, config_path = app_client
    seed_store(stores_root / "demo")
    config_path.write_text(json.dumps({
        **ONLY_SERVERS, "openrouter_max_parallel": 6,
        "synthesis": {"label": {"model_a": "demo-27b", "model_b": "x/other", "judge_model": "demo-120b",
                                "workers": 3}},
        "openrouter_api_key": "k"}), encoding="utf-8")
    return client


def test_the_settings_panel_shows_workers_and_max_parallel(client):
    page = " ".join(client.get("/store/demo/step/label").text.split())
    assert "<td>workers for classifying estimates</td><td><code>3</code></td>" in page
    assert "<td>max_parallel</td><td><code>campus 4, OpenRouter 6</code></td>" in page


def test_a_cancel_says_how_many_calls_it_waits_for(client, monkeypatch):
    sent, back = threading.Barrier(4), threading.Event()

    def runner(*_args, **_more):
        def run(control):
            def call():
                with control.meter.call(b"{}"):
                    sent.wait(5)
                    back.wait(5)
            workers = [threading.Thread(target=call) for _ in range(3)]
            for worker in workers:
                worker.start()
            for worker in workers:
                worker.join()
            control.on_progress({"phase": "extract"})
        return run
    monkeypatch.setattr(pipeline, "runner", runner)
    client.post("/store/demo/step/extract/run", data={"confirm": "yes"})
    sent.wait(5)
    assert client.get("/store/demo/run").json()["cancel_note"] is None
    client.post("/store/demo/run/cancel")
    said = "No new model calls start. Waiting for the 3 calls already sent to come back."
    assert client.get("/store/demo/run").json()["cancel_note"] == f"Cancelling. {said}"
    assert said in client.get("/store/demo/step/extract").text
    back.set()
    job = client.app.state.jobs.wait("demo")
    assert job.stopped == "cancelled"


@pytest.mark.parametrize("stage, block", [("find", "relevance_judge"), ("extract", "extract"),
                                          ("fidelity", "fidelity_judge")])
def test_the_command_the_step_and_the_older_page_all_pass_the_setting(app_client, monkeypatch, stage, block):
    from living_evidence.tools.digest import gate
    from living_evidence.tools.schema import steps
    from living_evidence.tools.schema.cli import main
    from living_evidence.tools.state.io import load_state, save_state
    from living_evidence.tools.state.ledger import Picos, Protocol
    from tests.webapp.test_budget import _paid, _patch_stage, _post
    client, stores_root, config_path = app_client
    store = stores_root / "demo"
    seed_store(store)
    state = load_state(store)
    state.protocol = Protocol(research_question="q", picos=Picos(population="adults"), scope_string="s")
    save_state(state, store)
    cfg = {"openrouter_api_key": "k", "citation_verify_cmd": ["true"], block: {"workers": 3}}
    config_path.write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.setattr(gate, "preflight_gate", lambda setup: None)
    passed = []
    _patch_stage(monkeypatch, stage, lambda *a, **k: passed.append(k.get("workers")) or _paid(0)())
    options = ["glp-1", "--retmax", "5"] if stage == "find" else []
    main([stage, *options, "--store", str(store), "--config", str(config_path)])
    {"find": lambda: steps.find_step(store, cfg, config_path, query="glp-1", on_progress=lambda e: None),
     "extract": lambda: steps.extract_step(store, cfg, on_progress=lambda e: None),
     "fidelity": lambda: steps.fidelity_step(store, cfg, on_progress=lambda e: None)}[stage]()
    _post(client, stage)
    assert passed == [3, 3, 3]


def test_closing_the_app_stops_a_run_after_the_calls_in_flight_and_records_them(app_client, monkeypatch):
    from living_evidence.agent import openrouter_judge
    from living_evidence.tools.parallel import side_by_side
    from living_evidence.tools.state.io import load_state
    from tests.fake_models import FakeModels
    _client, stores_root, config_path = app_client
    store = stores_root / "demo"
    seed_store(store)
    sent = threading.Event()
    models = FakeModels(delay=0.1, cost=0.01, on_call=lambda n: sent.set()).install(monkeypatch)
    body = json.dumps({"model": "x/other", "messages": [{"content": "s"}, {"content": "Paper text:\n"}]}).encode()

    def study(_number):
        for _call in range(50):
            openrouter_judge._default_post("https://openrouter.ai/x", {}, body)

    def run(_control):
        with side_by_side(study, range(20), 4) as studies:
            list(studies)
    from fastapi.testclient import TestClient
    from living_evidence.webapp.app import create_app
    with TestClient(create_app(stores_root=str(stores_root), config_path=str(config_path))) as client:
        job = client.app.state.jobs.start("demo", "extract", store, run)
        assert sent.wait(5)
    assert job.done and job.stopped == "cancelled" and models.calls <= 8
    assert load_state(store).spend_usd["extract"] == pytest.approx(models.calls * 0.01)
