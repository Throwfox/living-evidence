import json
import pytest
from living_evidence.tools.extract.extractor import (
    ClaimExtractor, FakeExtractor, ExtractorUnreachable,
)
from living_evidence.agent.openrouter_extractor import OpenRouterClaimExtractor
from living_evidence.agent.dual_extractor import DualExtractorReconciler


def _resp(content):
    return json.dumps({"choices": [{"message": {"content": content}}]}).encode()


DRAFT = {
    "frame": "PICO",
    "population": {"label": "women BMI>=25", "quote": "women aged 45-80", "confidence": 0.9},
    "intervention": {"label": "GLP-1 RA", "quote": "GLP-1 RA exposure", "confidence": 0.95},
    "comparator": {"label": "non-users", "quote": "vs non-users", "confidence": 0.9},
    "outcome": {"label": "breast cancer incidence", "level": "clinical",
                "quote": "incident breast cancer", "confidence": 0.92},
    "finding": {"effect": "HR", "value": 0.78, "ci": [0.65, 0.93], "direction": "lower",
                "quote": "HR 0.78 (0.65-0.93)"},
}


def test_fake_extractor_satisfies_protocol():
    fe = FakeExtractor([DRAFT])
    assert isinstance(fe, ClaimExtractor)
    out = fe.extract("text", "scope", "Title")
    assert out == [DRAFT] and out[0] is not DRAFT  # copy


def test_openrouter_extractor_parses_array():
    posts = []
    def post(url, headers, body):
        posts.append(json.loads(body))
        return _resp(json.dumps([DRAFT]))
    ex = OpenRouterClaimExtractor("k", "model-x", post=post)
    out = ex.extract("full text", "scope", "Title")
    assert len(out) == 1 and out[0]["outcome"]["label"] == "breast cancer incidence"
    assert posts[0]["model"] == "model-x"


def test_openrouter_extractor_strips_fences_and_filters_nondict():
    def post(u, h, b):
        return _resp("```json\n[{\"frame\":\"PICO\"}, \"junk\", 42]\n```")
    out = OpenRouterClaimExtractor("k", "m", post=post).extract("t", "s", "T")
    assert out == [{"frame": "PICO"}]


def test_openrouter_extractor_unreachable_on_bad_json():
    def post(u, h, b):
        return _resp("not json{")
    with pytest.raises(ExtractorUnreachable):
        OpenRouterClaimExtractor("k", "m", post=post).extract("t", "s", "T")


def test_openrouter_extractor_unreachable_on_non_array():
    def post(u, h, b):
        return _resp(json.dumps({"frame": "PICO"}))
    with pytest.raises(ExtractorUnreachable):
        OpenRouterClaimExtractor("k", "m", post=post).extract("t", "s", "T")


def test_dual_extractor_uses_judge_output():
    # A, B, then judge — route by the system prompt content.
    final = [{**DRAFT, "_review": ["comparator"]}]
    def post(url, headers, body):
        sysmsg = json.loads(body)["messages"][0]["content"]
        if "adjudicating two independent" in sysmsg:
            return _resp(json.dumps(final))
        return _resp(json.dumps([DRAFT]))
    out = DualExtractorReconciler("k", "a", "b", "judge", post=post).extract("t", "s", "T")
    assert out == final
    assert out[0]["_review"] == ["comparator"]


def test_dual_extractor_judge_down_falls_back_to_A_all_flagged():
    calls = {"n": 0}
    def post(url, headers, body):
        sysmsg = json.loads(body)["messages"][0]["content"]
        if "adjudicating two independent" in sysmsg:
            raise OSError("judge down")
        return _resp(json.dumps([DRAFT]))
    out = DualExtractorReconciler("k", "a", "b", "judge", post=post).extract("t", "s", "T")
    assert len(out) == 1
    # every non-underscore field flagged for human review
    assert set(out[0]["_review"]) == {"frame", "population", "intervention",
                                      "comparator", "outcome", "finding"}


def test_dual_extractor_reviewer_down_propagates():
    def post(url, headers, body):
        raise OSError("reviewer A down")
    with pytest.raises(ExtractorUnreachable):
        DualExtractorReconciler("k", "a", "b", "judge", post=post).extract("t", "s", "T")


def _system_sent(post_calls):
    return json.loads(post_calls[-1])["messages"][0]["content"]


def test_extractor_specializes_system_prompt_by_study_type():
    from living_evidence.agent.openrouter_extractor import _system_for
    base = _system_for(None)
    assert "CASE REPORT" not in base and "SYSTEMATIC REVIEW" not in base
    assert "CASE REPORT" in _system_for("case_report")
    assert "SYSTEMATIC REVIEW" in _system_for("synthesis")
    assert "primary and secondary" in _system_for("primary")
    # all tiers keep the base own-findings rule
    for st in (None, "case_report", "synthesis", "primary"):
        assert "cited works" in _system_for(st)


def test_openrouter_extractor_sends_tier_system(monkeypatch=None):
    sent = []
    def post(url, headers, body):
        sent.append(body)
        return _resp(json.dumps([DRAFT]))
    ex = OpenRouterClaimExtractor("k", "m", post=post)
    ex.extract("txt", "scope", "Title", study_type="synthesis")
    assert "SYSTEMATIC REVIEW" in _system_sent(sent)


def test_dual_extractor_threads_study_type_to_reviewers():
    seen = []
    def post(url, headers, body):
        seen.append(json.loads(body)["messages"][0]["content"])
        sysmsg = json.loads(body)["messages"][0]["content"]
        if "adjudicating two independent" in sysmsg:
            return _resp(json.dumps([DRAFT]))
        return _resp(json.dumps([DRAFT]))
    DualExtractorReconciler("k", "a", "b", "judge", post=post).extract(
        "t", "s", "T", study_type="case_report")
    # both reviewer system prompts carry the case-report tier block
    reviewer_systems = [s for s in seen if "adjudicating" not in s]
    assert len(reviewer_systems) == 2
    assert all("CASE REPORT" in s for s in reviewer_systems)
