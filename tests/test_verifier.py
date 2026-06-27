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
    def post(u, h, b):
        return _resp(json.dumps({"status": "mismatch", "reason": "Table 3 = 2.50", "source_value": "2.50"}))
    v = OpenRouterClaimVerifier("k", "m", post=post).verify(_claim(), "src text")
    assert v["status"] == "mismatch" and v["source_value"] == "2.50"


def test_openrouter_verifier_bad_status_unreachable():
    def post(u, h, b):
        return _resp(json.dumps({"status": "maybe"}))
    with pytest.raises(VerifierUnreachable):
        OpenRouterClaimVerifier("k", "m", post=post).verify(_claim(), "s")


def test_openrouter_verifier_network_unreachable():
    def post(u, h, b):
        raise OSError("down")
    with pytest.raises(VerifierUnreachable):
        OpenRouterClaimVerifier("k", "m", post=post).verify(_claim(), "s")


def test_dual_verifier_agreement_short_circuits():
    calls = {"n": 0}
    def post(u, h, b):
        calls["n"] += 1
        return _resp(json.dumps({"status": "verified", "reason": "ok", "source_value": None}))
    out = DualVerifier("k", "a", "b", "j", post=post).verify(_claim(), "s")
    assert out["status"] == "verified" and calls["n"] == 2  # no judge call when A==B


def test_dual_verifier_disagreement_uses_judge():
    def post(url, headers, body):
        sysmsg = json.loads(body)["messages"][0]["content"]
        if "Adjudicate" in sysmsg:
            return _resp(json.dumps({"status": "mismatch", "reason": "Table 3", "source_value": "2.50"}))
        # A says verified, B says mismatch -> disagree
        return _resp(json.dumps({"status": "verified" if "A" else "x", "reason": "", "source_value": None}))
    # make A verified, B mismatch via call order
    seq = iter([{"status": "verified"}, {"status": "mismatch"}])
    def post2(url, headers, body):
        sysmsg = json.loads(body)["messages"][0]["content"]
        if "Adjudicate" in sysmsg:
            return _resp(json.dumps({"status": "mismatch", "reason": "Table 3 = 2.50", "source_value": "2.50"}))
        return _resp(json.dumps({**next(seq), "reason": "", "source_value": None}))
    out = DualVerifier("k", "a", "b", "j", post=post2).verify(_claim(), "s")
    assert out["status"] == "mismatch" and out["source_value"] == "2.50"


def test_dual_verifier_judge_down_takes_more_severe():
    seq = iter([{"status": "verified"}, {"status": "mismatch"}])
    def post(url, headers, body):
        sysmsg = json.loads(body)["messages"][0]["content"]
        if "Adjudicate" in sysmsg:
            raise OSError("judge down")
        return _resp(json.dumps({**next(seq), "reason": "", "source_value": None}))
    out = DualVerifier("k", "a", "b", "j", post=post).verify(_claim(), "s")
    assert out["status"] == "mismatch"  # more severe of verified/mismatch


def test_dual_verifier_reviewer_down_propagates():
    def post(u, h, b):
        raise OSError("A down")
    with pytest.raises(VerifierUnreachable):
        DualVerifier("k", "a", "b", "j", post=post).verify(_claim(), "s")
