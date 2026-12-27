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
    extractor = OpenRouterClaimExtractor("k", "m", post=post)
    out = extractor.extract("t", "s", "T")
    assert out[0]["frame"] == "PICO"
    assert out[0]["_review"] == ["missing source evidence anchor"]
    assert out[0]["_source_chunk"]["core_end_char"] == 1
    assert extractor.last_trace[0]["output"] == [{"frame": "PICO"}, "junk", 42]


def test_openrouter_extractor_accepts_first_array_before_trailing_text():
    def post(u, h, b):
        return _resp(json.dumps([DRAFT]) + "\nExtraction complete.")
    out = OpenRouterClaimExtractor("k", "m", post=post).extract("t", "s", "T")
    assert len(out) == 1
    assert out[0]["finding"]["value"] == 0.78


def test_openrouter_extractor_retries_parse_failure_and_records_attempts():
    calls = {"n": 0}

    def post(u, h, b):
        calls["n"] += 1
        if calls["n"] == 1:
            return _resp('[{"finding": "unterminated}')
        return _resp(json.dumps([DRAFT]))

    extractor = OpenRouterClaimExtractor(
        "k", "m", post=post, max_attempts=2, sleep=lambda _seconds: None)
    out = extractor.extract("t", "s", "T")
    assert len(out) == 1
    assert calls["n"] == 2
    assert [x["outcome"] for x in extractor.last_trace[0]["attempt_history"]] == [
        "parse_error", "success",
    ]


def test_openrouter_extractor_retries_network_failure():
    calls = {"n": 0}

    def post(u, h, b):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("temporary 503")
        return _resp(json.dumps([DRAFT]))

    extractor = OpenRouterClaimExtractor(
        "k", "m", post=post, max_attempts=2, sleep=lambda _seconds: None)
    assert extractor.extract("t", "s", "T")
    assert calls["n"] == 2


def test_openrouter_extractor_nontext_content_is_traced_failure():
    def post(u, h, b):
        return _resp([{"frame": "PICO"}])

    extractor = OpenRouterClaimExtractor("k", "m", post=post)
    with pytest.raises(ExtractorUnreachable):
        extractor.extract("t", "s", "T")
    assert extractor.last_trace[0]["error"] == "extractor response content is not text"
    assert extractor.last_trace[0]["output"]


def test_dual_extractor_nontext_judge_content_is_traced_and_falls_back():
    def post(url, headers, body):
        sysmsg = json.loads(body)["messages"][0]["content"]
        if "adjudicating two independent" in sysmsg:
            return _resp([DRAFT])
        return _resp(json.dumps([DRAFT]))

    extractor = DualExtractorReconciler("k", "a", "b", "judge", post=post)
    out = extractor.extract("t", "s", "T")
    assert out[0]["_review"]
    judge_trace = [x for x in extractor.last_trace if x["role"] == "judge"]
    assert judge_trace[0]["error"] == "reconciliation response content is not text"
    assert judge_trace[0]["output"]


def test_openrouter_extractor_unreachable_on_bad_json():
    def post(u, h, b):
        return _resp("not json{")
    with pytest.raises(ExtractorUnreachable):
        OpenRouterClaimExtractor("k", "m", post=post).extract("t", "s", "T")


def test_openrouter_extractor_unreachable_on_non_array():
    def post(u, h, b):
        return _resp(json.dumps({"frame": "PICO"}))
    extractor = OpenRouterClaimExtractor("k", "m", post=post)
    with pytest.raises(ExtractorUnreachable):
        extractor.extract("t", "s", "T")
    assert extractor.last_trace[0]["error"] == "expected a JSON array, got dict"
    assert "frame" in extractor.last_trace[0]["output"]
    assert "PICO" in extractor.last_trace[0]["output"]


def test_dual_extractor_uses_judge_output():
    # A, B, then judge — route by the system prompt content.
    final = [{**DRAFT, "_review": ["comparator"]}]
    def post(url, headers, body):
        sysmsg = json.loads(body)["messages"][0]["content"]
        if "adjudicating two independent" in sysmsg:
            return _resp(json.dumps(final))
        return _resp(json.dumps([DRAFT]))
    out = DualExtractorReconciler("k", "a", "b", "judge", post=post).extract("t", "s", "T")
    assert out[0]["finding"] == final[0]["finding"]
    assert "comparator" in out[0]["_review"]
    assert out[0]["_source_chunk"]["chunk_id"].startswith("ch_")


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
    assert {"frame", "population", "intervention", "comparator", "outcome",
            "finding"}.issubset(set(out[0]["_review"]))


def test_dual_extractor_bad_judge_response_retains_bounded_raw_output():
    def post(url, headers, body):
        sysmsg = json.loads(body)["messages"][0]["content"]
        if "adjudicating two independent" in sysmsg:
            return b"bad reconciliation response"
        return _resp(json.dumps([DRAFT]))
    ex = DualExtractorReconciler("k", "a", "b", "judge", post=post)
    out = ex.extract("t", "s", "T")
    assert out[0]["_review"]
    judge_trace = [x for x in ex.last_trace if x["role"] == "judge"]
    assert len(judge_trace) == 1
    assert "bad reconciliation response" in judge_trace[0]["output"]


def test_dual_extractor_reviewer_down_propagates():
    def post(url, headers, body):
        raise OSError("reviewer A down")
    with pytest.raises(ExtractorUnreachable):
        DualExtractorReconciler("k", "a", "b", "judge", post=post).extract("t", "s", "T")


def test_dual_extractor_reviewer_failure_trace_is_current_not_stale():
    calls = {"n": 0}
    def post(url, headers, body):
        calls["n"] += 1
        if calls["n"] == 4:  # reviewer A on the second extraction
            raise OSError("current A failure")
        sysmsg = json.loads(body)["messages"][0]["content"]
        if "adjudicating two independent" in sysmsg:
            return _resp(json.dumps([DRAFT]))
        return _resp(json.dumps([DRAFT]))
    ex = DualExtractorReconciler("k", "a", "b", "judge", post=post)
    ex.extract("first", "s", "T")
    # One extractor failing no longer loses the chunk: the other's drafts are kept.
    # The trace must still be this extraction's own, with the current failure in it.
    ex.extract("second", "s", "T")
    assert [t["role"] for t in ex.last_trace] == ["extractor_a", "extractor_b", "single_extractor"]
    assert "current A failure" in ex.last_trace[0]["error"]
    assert ex.last_trace[2]["kept"] == "extractor_b" and ex.last_trace[2]["failed"] == "extractor_a"


def _system_sent(post_calls):
    return json.loads(post_calls[-1])["messages"][0]["content"]


def test_extractor_specializes_system_prompt_by_study_type():
    from living_evidence.agent.openrouter_extractor import _system_for
    base = _system_for(None)
    assert "CASE REPORT" not in base and "SYSTEMATIC REVIEW" not in base
    assert "CASE REPORT" in _system_for("case_report")
    assert "SYSTEMATIC REVIEW" in _system_for("synthesis")
    primary = _system_for("primary")
    assert "for all of its outcomes: primary, secondary and safety (adverse event) outcomes alike" in primary
    # the old sentence named primary and secondary outcomes only; the extractor then
    # left safety results out, against label rule 9
    assert "primary and secondary outcome estimates" not in primary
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
