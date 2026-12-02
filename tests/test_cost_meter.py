"""Counting what model calls cost, and stopping at a cap."""
import io
import json

import pytest

from living_evidence.agent import openrouter_judge
from living_evidence.tools.cost.estimate import estimate_extraction
from living_evidence.tools.cost.meter import (
    BudgetExceeded, CostMeter, active_meter, metering,
)
from living_evidence.tools.cost.prices import price_table, token_cost

MODELS = {
    "extractor_a": "anthropic/claude-haiku-4.5", "extractor_b": "google/gemini-3-flash-preview",
    "judge": "anthropic/claude-sonnet-4.6", "verifier_a": "anthropic/claude-haiku-4.5",
    "verifier_b": "google/gemini-3-flash-preview", "verify_judge": "anthropic/claude-sonnet-4.6",
}


def _response(*, cost=None, model="anthropic/claude-haiku-4.5", prompt=1000, completion=1000):
    usage = {"prompt_tokens": prompt, "completion_tokens": completion}
    if cost is not None:
        usage["cost"] = cost
    return json.dumps({"model": model, "usage": usage,
                       "choices": [{"message": {"content": "{}"}}]}).encode()


def _request(model="anthropic/claude-haiku-4.5"):
    return json.dumps({"model": model, "messages": []}).encode()


def test_recorded_cost_is_what_the_provider_reports():
    meter = CostMeter()
    meter.record(_request(), _response(cost=0.075463))
    meter.record(_request(), _response(cost=0.01))
    assert meter.spent_usd == pytest.approx(0.085463)
    assert meter.calls == 2


def test_cost_falls_back_to_the_price_table_when_none_is_reported():
    meter = CostMeter(prices=price_table({}))
    meter.record(_request(), _response(prompt=1_000_000, completion=1_000_000))
    assert meter.spent_usd == pytest.approx(1.00 + 5.00)   # haiku 4.5: $1 in, $5 out per million


def test_config_prices_override_the_defaults():
    table = price_table({"pricing": {"x/model": {"input_per_mtok": 2, "output_per_mtok": 8}}})
    assert token_cost("x/model", 500_000, 250_000, table) == pytest.approx(1.0 + 2.0)
    assert token_cost("unknown/model", 1, 1, table) is None


def test_cap_stops_the_next_call_once_it_is_reached():
    meter = CostMeter(cap_usd=0.05)
    meter.check()                                   # nothing spent yet
    meter.record(_request(), _response(cost=0.06))
    with pytest.raises(BudgetExceeded) as stop:
        meter.check()
    assert stop.value.spent_usd == pytest.approx(0.06)
    assert stop.value.cap_usd == 0.05


def test_budget_stop_is_not_an_ordinary_exception():
    # The agents turn `Exception` into "model unreachable" and carry on. A cost
    # stop must end the run instead, so it must not be caught by those handlers.
    assert not issubclass(BudgetExceeded, Exception)


def test_a_call_that_cannot_be_priced_stops_a_capped_run():
    meter = CostMeter(cap_usd=1.0, prices=price_table({}))
    with pytest.raises(BudgetExceeded, match="no price"):
        meter.record(_request("new/unknown-model"), _response(model="new/unknown-model"))


def test_a_call_that_cannot_be_priced_is_only_counted_without_a_cap():
    meter = CostMeter(prices=price_table({}))
    meter.record(_request("new/unknown-model"), _response(model="new/unknown-model"))
    assert meter.unpriced_calls == 1 and meter.spent_usd == 0


def test_a_response_without_usage_costs_nothing():
    meter = CostMeter(cap_usd=1.0)
    meter.record(_request(), b'{"error": {"message": "upstream timeout"}}')
    meter.record(_request(), b"not json")
    assert meter.spent_usd == 0 and meter.calls == 2


def _fake_urlopen(sent, payload):
    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def urlopen(request, timeout=None):
        sent.append(request.full_url)
        return _Resp(payload)
    return urlopen


def test_every_model_call_goes_through_the_active_meter(monkeypatch):
    sent = []
    monkeypatch.setattr(openrouter_judge.urllib.request, "urlopen",
                        _fake_urlopen(sent, _response(cost=0.02)))
    with metering(CostMeter()) as meter:
        openrouter_judge._default_post("https://example.invalid/v1", {}, _request())
    assert meter.spent_usd == pytest.approx(0.02) and len(sent) == 1
    assert active_meter() is None


def test_no_request_is_sent_once_the_cap_is_reached(monkeypatch):
    sent = []
    monkeypatch.setattr(openrouter_judge.urllib.request, "urlopen",
                        _fake_urlopen(sent, _response(cost=0.02)))
    with pytest.raises(BudgetExceeded):
        with metering(CostMeter(cap_usd=0.03)):
            for _ in range(5):
                openrouter_judge._default_post("https://example.invalid/v1", {}, _request())
    assert len(sent) == 2      # 0.02, then 0.04 >= cap: the third call is never sent


def test_extraction_estimate_counts_three_calls_per_chunk_plus_verification():
    estimate = estimate_extraction([10216, 10216], MODELS, price_table({}))
    assert estimate["calls"]["extractor_a"] == 2
    assert estimate["calls"]["extractor_b"] == 2
    assert estimate["calls"]["reconciliation_judge"] == 2
    assert estimate["calls"]["verification_estimated"] > 0
    # Two full-size chunks cost about $0.76 at the rates recorded in October 2026.
    assert 0.6 < estimate["expected_usd"] < 0.9
    assert estimate["high_usd"] > estimate["expected_usd"]
    assert estimate["unpriced_models"] == []


def test_extraction_estimate_is_zero_for_no_chunks():
    estimate = estimate_extraction([], MODELS, price_table({}))
    assert estimate["expected_usd"] == 0 and estimate["high_usd"] == 0
    assert sum(estimate["calls"].values()) == 0


def test_extraction_estimate_names_models_it_cannot_price():
    models = {**MODELS, "judge": "new/unknown-model"}
    estimate = estimate_extraction([10216], models, price_table({}))
    assert estimate["unpriced_models"] == ["new/unknown-model"]


def test_protocol_drafting_calls_are_metered_too(monkeypatch):
    from living_evidence.agent import openrouter_intent
    sent = []
    monkeypatch.setattr(openrouter_intent.urllib.request, "urlopen",
                        _fake_urlopen(sent, _response(cost=0.02)))
    with metering(CostMeter()) as meter:
        openrouter_intent._default_post("https://example.invalid/v1", {}, _request())
    assert meter.spent_usd == pytest.approx(0.02) and len(sent) == 1
