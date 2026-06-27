import pytest
from living_evidence.tools.fidelity.judge import (
    FidelityJudge, FakeFidelityJudge, FidelityUnreachable)


def test_fake_returns_configured_result():
    res = {"headline_claims": [{"text": "X reduces Y", "verdict": "overclaim",
                                "mapped_claim_ids": ["c_1"], "rationale": "drops CI"}],
           "fetched": "full-text"}
    j = FakeFidelityJudge(result=res)
    assert isinstance(j, FidelityJudge)
    assert j.judge("t", "a", [{"claim_id": "c_1"}]) == res


def test_fake_can_raise_unreachable():
    j = FakeFidelityJudge(raise_=True)
    with pytest.raises(FidelityUnreachable):
        j.judge("t", "a", [])


def test_fake_default_is_none():
    assert FakeFidelityJudge().judge("t", "a", []) is None
