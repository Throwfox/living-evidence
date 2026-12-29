"""The model side of the completeness check: what is sent, what is read, what it costs."""
import json

import pytest

from living_evidence.agent.openrouter_fidelity import OpenRouterFidelityJudge, prompt_chars
from living_evidence.tools.cost.estimate import estimate_fidelity
from living_evidence.tools.fidelity.judge import FakeFidelityJudge, FidelityJudge, FidelityUnreachable

NUMBERS = [{"n": 2, "kind": "ratio", "measure": "HR", "value": "0.80", "low": None, "high": None, "percent": False,
            "text": "The risk was lower (HR 0.80, P = .01)."}]
CLAIMS = [{"claim_id": "c_1", "outcome": "colon cancer", "comparator": "insulin", "effect": "HR", "value": 0.8,
           "ci": [0.7, 0.95], "time_frame": "5 years"}]


def _judge(content, sent=None):
    def post(url, headers, payload):
        if sent is not None:
            sent.append(json.loads(payload)["messages"])
        return json.dumps({"choices": [{"message": {"content": content}}]}).encode()
    return OpenRouterFidelityJudge("k", "m", post=post)


def test_the_numbers_go_with_their_sentence_and_the_findings():
    sent = []
    judge = _judge(json.dumps({"numbers": [{"n": 2, "is": "result", "claim_ids": ["c_1"], "note": "why"}]}), sent)
    assert isinstance(judge, FidelityJudge) and isinstance(FakeFidelityJudge(), FidelityJudge)
    assert judge.settle("title", "abstract", NUMBERS, CLAIMS) == [
        {"n": 2, "is": "result", "claim_ids": ["c_1"], "note": "why"}]
    user = sent[0][1]["content"]
    assert "2. HR 0.80" in user and "The risk was lower (HR 0.80, P = .01)." in user
    assert "c_1" in user and "time=5 years" in user
    assert prompt_chars("title", "abstract", NUMBERS, CLAIMS) == sum(len(m["content"]) for m in sent[0])


def test_nobody_judges_the_authors_wording():
    sent = []
    _judge("{}", sent).settle("t", "a", NUMBERS, CLAIMS)
    assert not any(word in sent[0][0]["content"].lower() for word in ("overclaim", "caveat", "faithful"))


def test_network_error_raises_unreachable():
    def boom(url, headers, payload):
        raise OSError("down")
    with pytest.raises(FidelityUnreachable):
        OpenRouterFidelityJudge("k", "m", post=boom).settle("t", "a", NUMBERS, CLAIMS)


@pytest.mark.parametrize("content", ["not json {", "{}", '{"numbers": "x"}', "[]"])
def test_an_unusable_answer_is_none(content):
    assert _judge(content).settle("t", "a", NUMBERS, CLAIMS) is None


def test_the_estimate_follows_what_is_sent():
    prices = {"m": (3.0, 15.0)}
    small, large = (estimate_fidelity(2, "m", prices, prompt_chars=chars, numbers=4) for chars in (20_000, 40_000))
    assert small["expected"] < large["expected"] and small["high"] > small["expected"] and small["calls"] == 2
    assert estimate_fidelity(2, "m", prices, prompt_chars=20_000, numbers=40)["expected"] > small["expected"]
    assert estimate_fidelity(0, "m", prices, prompt_chars=0, numbers=0)["expected"] == 0
