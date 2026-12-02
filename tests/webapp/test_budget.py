"""Runs started from the web app respect the project budget: they are refused
when it is used up, stopped when it is reached, and their spend is recorded."""
import io
import json

import pytest

from living_evidence.agent import openrouter_judge
from living_evidence.tools.cost.meter import CostMeter, active_meter, metering
from living_evidence.tools.state.io import load_state, save_state
from tests.webapp.conftest import seed_store

CALL_COST = 0.02


@pytest.fixture
def project(app_client):
    client, stores_root, config_path = app_client
    store = stores_root / "demo"
    seed_store(store)
    config_path.write_text(json.dumps({
        "openrouter_api_key": "sk-test", "citation_verify_cmd": ["true"],
    }), encoding="utf-8")
    return client, store


@pytest.fixture
def model_api(monkeypatch):
    """Stand-in for the model service: every request costs CALL_COST."""
    sent = []

    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def urlopen(request, timeout=None):
        sent.append(request.full_url)
        return _Resp(json.dumps({
            "model": "anthropic/claude-haiku-4.5",
            "usage": {"prompt_tokens": 10, "completion_tokens": 10, "cost": CALL_COST},
            "choices": [{"message": {"content": "[]"}}],
        }).encode())

    monkeypatch.setattr(openrouter_judge.urllib.request, "urlopen", urlopen)
    return sent


def _set_budget(store, budget, spent=None):
    state = load_state(store)
    state.budget_usd = budget
    state.spend_usd = dict(spent or {})
    save_state(state, store)


def _paid(calls):
    """A stage body that makes `calls` model requests through the real transport."""
    def run(*_args, **_kwargs):
        for _ in range(calls):
            openrouter_judge._default_post("https://example.invalid/v1", {},
                                           b'{"model": "anthropic/claude-haiku-4.5"}')
        return {"studies_extracted": 1, "claims": 0, "flagged_claims": 0, "needs_fulltext": [],
                "accepted": 0, "queued": 0, "rejected": 0, "flagged": 0, "total": 0, "trials": 0}
    return run


def _forbidden(*_args, **_kwargs):
    raise AssertionError("a paid stage must not start when the budget is used up")


def _patch_stage(monkeypatch, stage, fn):
    import living_evidence.tools.fidelity.run as fidelity_run
    import living_evidence.tools.pipeline.extract_run as extract_run
    import living_evidence.tools.pipeline.find_digest as find_digest
    import living_evidence.tools.pipeline.normalize_run as normalize_run
    import living_evidence.tools.sources.clinicaltrials as ct
    import living_evidence.tools.sources.pubmed as pm
    monkeypatch.setattr(pm, "search_pubmed", lambda *a, **k: [])
    monkeypatch.setattr(ct, "search_clinicaltrials", lambda *a, **k: [])
    target = {"find": (find_digest, "run_find_digest"), "extract": (extract_run, "run_extract"),
              "normalize": (normalize_run, "run_normalize"),
              "fidelity": (fidelity_run, "run_fidelity")}[stage]
    monkeypatch.setattr(*target, fn)


def _post(client, stage):
    data = {"query": "glp-1 cancer", "retmax": "25"} if stage == "find" else {}
    return client.post(f"/store/demo/{stage}", data=data)


@pytest.mark.parametrize("stage", ["find", "extract", "normalize", "fidelity"])
def test_paid_stage_is_refused_when_the_budget_is_used_up(project, model_api, monkeypatch, stage):
    client, store = project
    _set_budget(store, 5.0, {"extract": 5.0})
    _patch_stage(monkeypatch, stage, _forbidden)

    response = _post(client, stage)

    assert response.status_code == 409
    assert "budget" in response.text and "used up" in response.text
    assert model_api == []


def test_web_run_records_its_spend_in_the_project_ledger(project, model_api, monkeypatch):
    client, store = project
    _patch_stage(monkeypatch, "find", _paid(2))

    assert _post(client, "find").status_code == 200

    assert load_state(store).spend_usd["find"] == pytest.approx(2 * CALL_COST)


def test_web_run_stops_when_it_reaches_the_budget(project, model_api, monkeypatch):
    client, store = project
    _set_budget(store, 0.03)
    _patch_stage(monkeypatch, "find", _paid(5))

    response = _post(client, "find")

    assert response.status_code == 409
    assert "cost cap reached" in response.text
    assert len(model_api) == 2                      # the third request was never sent
    assert load_state(store).spend_usd["find"] == pytest.approx(2 * CALL_COST)


def test_a_web_run_does_not_leave_its_meter_active(project, model_api, monkeypatch):
    client, store = project
    _patch_stage(monkeypatch, "find", _paid(1))
    _post(client, "find")
    assert active_meter() is None


def test_meters_in_different_contexts_do_not_mix():
    # Two web requests can run at once; each must count only its own calls.
    import contextvars
    from living_evidence.tools.cost.meter import metering_in_context
    seen = {}

    def run(name):
        with metering_in_context(CostMeter()) as meter:
            seen[name] = active_meter() is meter

    contextvars.copy_context().run(run, "a")
    contextvars.copy_context().run(run, "b")
    assert seen == {"a": True, "b": True}
    assert active_meter() is None


def test_a_context_meter_takes_precedence_over_the_process_meter():
    from living_evidence.tools.cost.meter import metering_in_context
    with metering(CostMeter()) as process_meter:
        with metering_in_context(CostMeter()) as request_meter:
            assert active_meter() is request_meter
        assert active_meter() is process_meter
