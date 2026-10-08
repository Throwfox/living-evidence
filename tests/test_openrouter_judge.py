import json
import pytest

from living_evidence.agent.openrouter_judge import OpenRouterRelevanceJudge
from living_evidence.tools.find.relevance import (
    JudgeUnreachable, RelevanceJudge, ScreeningProtocol,
)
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
    assert captured["body"]["response_format"]["type"] == "json_schema"
    assert captured["body"]["provider"]["require_parameters"] is True
    assert v.prompt_version == "screening-v2"
    assert v.decision_trace[0]["model"] == "anthropic/claude-sonnet-4-6"


def test_model_prompt_receives_same_four_frozen_screening_fields():
    captured = {}

    def fake_post(url, headers, body):
        captured.update(json.loads(body))
        return _completion(
            '{"relevant": true, "confidence": 0.9, "reason": "on protocol", '
            '"study_class": null, "study_design": null}'
        )

    protocol = ScreeningProtocol(
        research_question="Does treatment affect cancer?",
        population="adults", intervention="GLP-1 RA",
        inclusion=["human studies"], exclusion=["animal only"],
        scope_string="protocol summary",
    )
    OpenRouterRelevanceJudge("k", "m", post=fake_post).judge(
        "database query string", protocol, "Paper title", "Paper abstract",
    )
    prompt = captured["messages"][1]["content"]
    assert protocol.render() in prompt
    assert "Search scope:\ndatabase query string" in prompt
    assert "Title: Paper title" in prompt
    assert "Abstract: Paper abstract" in prompt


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


@pytest.mark.parametrize("content", [
    '{"relevant": true, "confidence": "high", "reason": "ok"}',
    '{"relevant": true, "confidence": 1.2, "reason": "ok"}',
    '{"relevant": true, "confidence": 0.8, "reason": 7}',
])
def test_valid_json_with_invalid_verdict_fields_is_unreachable(content):
    def fake_post(url, headers, body):
        return _completion(content)

    judge = OpenRouterRelevanceJudge(api_key="k", model="m", post=fake_post)
    with pytest.raises(JudgeUnreachable):
        judge.judge("q", "s", "t", "a")
    assert judge.last_trace[0]["outcome"] == "parse_error"
    assert judge.last_trace[0]["output"]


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


def test_prompt_carries_design_exclusion_policy_and_classification_rule():
    from living_evidence.tools.find.relevance import ScreeningProtocol
    captured = {}

    def fake_post(url, headers, body):
        captured["body"] = json.loads(body)
        return _completion('{"relevant": true, "confidence": 0.9, "reason": "ok"}')

    proto = ScreeningProtocol(research_question="RQ", design_exclusions=["synthesis"])
    OpenRouterRelevanceJudge("k", "m", post=fake_post).judge("q", proto, "t", "a")
    system = captured["body"]["messages"][0]["content"]
    user = captured["body"]["messages"][1]["content"]
    assert "Design-exclusion policy" in user and "- synthesis" in user
    assert "design-exclusion policy" in system.lower()
    assert "not by whether" in system          # D3: classify by actual design


def test_prompt_version_reflects_the_design_exclusion_prompt():
    """_SYSTEM gained the design-exclusion policy text, so verdicts must not carry v1."""
    from living_evidence.agent.openrouter_judge import PROMPT_VERSION
    assert PROMPT_VERSION == "screening-v2"
    judge = OpenRouterRelevanceJudge(
        "k", "m", post=lambda url, headers, body: _completion(
            '{"relevant": true, "confidence": 0.9, "reason": "r"}'))
    v = judge.judge("q", "scope", "t", "a")
    assert v.prompt_version == "screening-v2"
    assert {t["prompt_version"] for t in v.decision_trace} == {"screening-v2"}
