import json
import pytest
from living_evidence.tools.extract.verifier import (
    ClaimVerifier, FakeVerifier, VerifierUnreachable,
)
from living_evidence.agent.openrouter_verifier import OpenRouterClaimVerifier
from living_evidence.agent.dual_verifier import DualVerifier
from living_evidence.tools.schema.models import Claim, Facet, Finding


def _claim(ck="ck_1"):
    return Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                 intervention=Facet(label="Tirzepatide", quote="tirzepatide"),
                 outcome=Facet(label="thyroid cancer", quote="thyroid cancer"),
                 population=Facet(label="adults"), content_key=ck,
                 finding=Finding(effect="OR", value=1.22, ci=[0.22, 6.8], quote="OR 1.22"))


def _resp(content):
    return json.dumps({"choices": [{"message": {"content": content}}]}).encode()


def test_fake_verifier_satisfies_protocol_and_keys():
    fv = FakeVerifier(default={"status": "verified", "reason": "ok", "source_value": None},
                      by_key={"ck_1": {"status": "mismatch", "reason": "Table 3 says 2.50", "source_value": "2.50"}})
    assert isinstance(fv, ClaimVerifier)
    assert fv.verify(_claim("ck_1"), "src")["status"] == "mismatch"
    assert fv.verify(_claim("ck_other"), "src")["status"] == "verified"


def test_openrouter_verifier_parses_verdict():
    captured = {}
    def post(u, h, b):
        captured["body"] = json.loads(b)
        return _resp(json.dumps({"status": "mismatch", "reason": "Table 3 = 2.50", "source_value": "2.50"}))
    v = OpenRouterClaimVerifier("k", "m", post=post).verify(_claim(), "src text")
    assert v["status"] == "mismatch" and v["source_value"] == "2.50"
    assert v["_meta"]["backend"] == "openrouter"
    assert v["_meta"]["model"] == "m" and v["_meta"]["attempts"] == 1
    assert v["_meta"]["call_trace"][0]["outcome"] == "success"
    assert v["_meta"]["call_trace"][0]["prompt_version"] == "claim-verification-v5-analysis-in-brief"
    assert captured["body"]["response_format"]["type"] == "json_schema"
    assert captured["body"]["provider"]["require_parameters"] is True


def test_openrouter_verifier_parses_fenced_json_with_surrounding_text():
    def post(u, h, b):
        return _resp('Result follows:\n```json\n{"status":"verified","reason":"ok"}\n```\nDone.')
    v = OpenRouterClaimVerifier("k", "m", post=post).verify(_claim(), "src text")
    assert v["status"] == "verified"


def test_openrouter_verifier_retries_malformed_response_once():
    responses = iter([_resp("not json"), _resp('{"status":"verified","reason":"ok"}')])
    calls = {"n": 0}
    def post(u, h, b):
        calls["n"] += 1
        return next(responses)
    v = OpenRouterClaimVerifier(
        "k", "m", post=post, max_attempts=2, sleep=lambda _seconds: None,
    ).verify(_claim(), "src text")
    assert v["status"] == "verified" and calls["n"] == 2
    assert v["_meta"]["attempts"] == 2
    assert [x["outcome"] for x in v["_meta"]["call_trace"]] == [
        "parse_error", "success",
    ]
    assert "not json" in v["_meta"]["call_trace"][0]["raw_response"]


@pytest.mark.parametrize("bad_verdict", [
    {"status": "verified", "reason": 42, "source_value": None},
    {"status": "verified", "reason": "ok", "source_value": ["1.0"]},
])
def test_openrouter_verifier_retries_valid_json_with_invalid_field_types(bad_verdict):
    responses = iter([
        _resp(json.dumps(bad_verdict)),
        _resp(json.dumps({"status": "verified", "reason": "ok", "source_value": None})),
    ])

    def post(u, h, b):
        return next(responses)

    verdict = OpenRouterClaimVerifier(
        "k", "m", post=post, max_attempts=2, sleep=lambda _seconds: None,
    ).verify(_claim(), "src text")
    assert verdict["status"] == "verified"
    assert [x["outcome"] for x in verdict["_meta"]["call_trace"]] == [
        "parse_error", "success",
    ]


def test_openrouter_verifier_bounds_raw_response_trace():
    def post(u, h, b):
        return _resp(json.dumps({"status": "verified", "reason": "x" * 4_000}))
    v = OpenRouterClaimVerifier("k", "m", post=post).verify(_claim(), "s")
    raw = v["_meta"]["call_trace"][0]["raw_response"]
    assert len(raw) < 2_100 and raw.endswith("…[truncated]")


def test_openrouter_verifier_bad_status_unreachable():
    def post(u, h, b):
        return _resp(json.dumps({"status": "maybe"}))
    with pytest.raises(VerifierUnreachable):
        OpenRouterClaimVerifier("k", "m", post=post, max_attempts=1).verify(_claim(), "s")


def test_openrouter_verifier_network_unreachable():
    def post(u, h, b):
        raise OSError("down")
    with pytest.raises(VerifierUnreachable) as caught:
        OpenRouterClaimVerifier("k", "m", post=post, max_attempts=2,
                                sleep=lambda _seconds: None).verify(_claim(), "s")
    assert caught.value.backend == "openrouter"
    assert caught.value.model == "m" and caught.value.attempts == 2
    assert caught.value.failure_type == "network_error"
    assert len(caught.value.call_trace) == 2


def test_dual_verifier_agreement_short_circuits():
    calls = {"n": 0}
    def post(u, h, b):
        calls["n"] += 1
        return _resp(json.dumps({"status": "verified", "reason": "ok", "source_value": None}))
    out = DualVerifier("k", "a", "b", "j", post=post,
                       sleep=lambda _seconds: None).verify(_claim(), "s")
    assert out["status"] == "verified" and calls["n"] == 2  # no judge call when A==B
    assert out["_meta"]["backend"] == "openrouter_dual"
    assert out["_meta"]["attempts"] == 2
    assert {x["component"] for x in out["_meta"]["call_trace"]} == {
        "verifier_a", "verifier_b",
    }


def test_dual_verifier_disagreement_uses_judge():
    judge_payload = {}
    def post(url, headers, body):
        sysmsg = json.loads(body)["messages"][0]["content"]
        if "Adjudicate" in sysmsg:
            return _resp(json.dumps({"status": "mismatch", "reason": "Table 3", "source_value": "2.50"}))
        # A says verified, B says mismatch -> disagree
        return _resp(json.dumps({"status": "verified" if "A" else "x", "reason": "", "source_value": None}))
    # make A verified, B mismatch via call order
    seq = iter([{"status": "verified"}, {"status": "mismatch"}])
    def post2(url, headers, body):
        parsed = json.loads(body)
        sysmsg = parsed["messages"][0]["content"]
        if "Adjudicate" in sysmsg:
            judge_payload.update(parsed)
            return _resp(json.dumps({"status": "mismatch", "reason": "Table 3 = 2.50", "source_value": "2.50"}))
        return _resp(json.dumps({**next(seq), "reason": "", "source_value": None}))
    out = DualVerifier("k", "a", "b", "j", post=post2).verify(_claim(), "s")
    assert out["status"] == "mismatch" and out["source_value"] == "2.50"
    assert out["_meta"]["attempts"] == 3
    assert any(x["component"] == "judge" for x in out["_meta"]["call_trace"])
    assert judge_payload["response_format"]["type"] == "json_schema"
    assert judge_payload["provider"]["require_parameters"] is True


def test_dual_verifier_judge_down_takes_more_severe():
    seq = iter([{"status": "verified"}, {"status": "mismatch"}])
    def post(url, headers, body):
        sysmsg = json.loads(body)["messages"][0]["content"]
        if "Adjudicate" in sysmsg:
            raise OSError("judge down")
        return _resp(json.dumps({**next(seq), "reason": "", "source_value": None}))
    out = DualVerifier("k", "a", "b", "j", post=post,
                       sleep=lambda _seconds: None).verify(_claim(), "s")
    assert out["status"] == "mismatch"  # more severe of verified/mismatch
    assert out["_meta"]["failure_type"] == "judge_unreachable_fallback"


def test_dual_verifier_reviewer_down_propagates():
    def post(u, h, b):
        raise OSError("A down")
    with pytest.raises(VerifierUnreachable):
        DualVerifier("k", "a", "b", "j", post=post,
                     sleep=lambda _seconds: None).verify(_claim(), "s")


def test_dual_verifier_b_failure_retains_a_success_trace():
    calls = {"n": 0}
    def post(u, h, b):
        calls["n"] += 1
        if calls["n"] == 1:
            return _resp(json.dumps({"status": "verified", "reason": "A ok",
                                     "source_value": None}))
        raise OSError("B down")
    with pytest.raises(VerifierUnreachable) as caught:
        DualVerifier("k", "a", "b", "j", post=post, max_attempts=1,
                     sleep=lambda _seconds: None).verify(_claim(), "s")
    assert caught.value.backend == "openrouter_dual"
    assert caught.value.attempts == 2
    assert [x["component"] for x in caught.value.call_trace] == [
        "verifier_a", "verifier_b"]
    assert caught.value.call_trace[0]["outcome"] == "success"
    assert caught.value.call_trace[1]["outcome"] == "network_error"
