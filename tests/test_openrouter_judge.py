import json
import pytest

from living_evidence.agent.openrouter_judge import OpenRouterRelevanceJudge
from living_evidence.tools.find.relevance import JudgeUnreachable, RelevanceJudge
from living_evidence.tools.schema.models import Relevance


def _completion(content: str) -> bytes:
    return json.dumps({"choices": [{"message": {"content": content}}]}).encode()


def test_parses_relevant_verdict():
    captured = {}

    def fake_post(url, headers, body):
        captured["url"] = url
        captured["body"] = json.loads(body)
        return _completion('{"relevant": true, "confidence": 0.92, "reason": "on topic"}')

    judge = OpenRouterRelevanceJudge(api_key="k", model="anthropic/claude-sonnet-4-6", post=fake_post)
    v = judge.judge("glp-1 cancer", "GLP-1 AND cancer", "A paper", "abstract")
    assert isinstance(v, Relevance)
    assert v.relevant is True
    assert v.confidence == 0.92
    assert v.reason == "on topic"
    assert v.judged_against == "GLP-1 AND cancer"
    assert "openrouter.ai" in captured["url"]
    assert captured["body"]["model"] == "anthropic/claude-sonnet-4-6"


def test_parses_content_with_code_fences():
    def fake_post(url, headers, body):
        return _completion('```json\n{"relevant": false, "confidence": 0.8, "reason": "off"}\n```')
    judge = OpenRouterRelevanceJudge(api_key="k", model="m", post=fake_post)
    v = judge.judge("q", "s", "t", "a")
    assert v.relevant is False
    assert v.reason == "off"


def test_satisfies_protocol():
    assert isinstance(OpenRouterRelevanceJudge(api_key="k", model="m", post=lambda *a: b""), RelevanceJudge)


def test_network_error_raises_judge_unreachable():
    def boom(url, headers, body):
        raise OSError("connection refused")
    judge = OpenRouterRelevanceJudge(api_key="k", model="m", post=boom)
    with pytest.raises(JudgeUnreachable):
        judge.judge("q", "s", "t", "a")


def test_malformed_completion_raises_judge_unreachable():
    def fake_post(url, headers, body):
        return b"not json at all"
    judge = OpenRouterRelevanceJudge(api_key="k", model="m", post=fake_post)
    with pytest.raises(JudgeUnreachable):
        judge.judge("q", "s", "t", "a")


def test_content_without_relevant_key_raises_judge_unreachable():
    def fake_post(url, headers, body):
        return _completion('{"confidence": 0.5}')  # missing "relevant"
    judge = OpenRouterRelevanceJudge(api_key="k", model="m", post=fake_post)
    with pytest.raises(JudgeUnreachable):
        judge.judge("q", "s", "t", "a")


def test_parses_fence_without_newline():
    def fake_post(url, headers, body):
        return _completion('```json{"relevant": true, "confidence": 0.7, "reason": "ok"}```')
    judge = OpenRouterRelevanceJudge(api_key="k", model="m", post=fake_post)
    v = judge.judge("q", "s", "t", "a")
    assert v.relevant is True
    assert v.reason == "ok"


def test_scope_none_judged_against_is_query():
    def fake_post(url, headers, body):
        return _completion('{"relevant": true, "confidence": 0.5, "reason": "x"}')
    judge = OpenRouterRelevanceJudge(api_key="k", model="m", post=fake_post)
    v = judge.judge("glp-1 cancer", None, "t", "a")
    assert v.judged_against == "glp-1 cancer"


def test_explicit_null_relevant_raises_judge_unreachable():
    def fake_post(url, headers, body):
        return _completion('{"relevant": null, "confidence": 0.5}')
    judge = OpenRouterRelevanceJudge(api_key="k", model="m", post=fake_post)
    with pytest.raises(JudgeUnreachable):
        judge.judge("q", "s", "t", "a")
