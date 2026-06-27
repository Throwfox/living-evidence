import json
import pytest
from living_evidence.agent.openrouter_fidelity import OpenRouterFidelityJudge
from living_evidence.tools.fidelity.judge import FidelityJudge, FidelityUnreachable


def _post_returning(content):
    def post(url, headers, payload):
        return json.dumps({"choices": [{"message": {"content": content}}]}).encode()
    return post


def test_parses_llm_json_and_returns_result():
    content = json.dumps({"headline_claims": [
        {"text": "reduces cancer", "verdict": "overclaim",
         "mapped_claim_ids": ["c_1", "c_unknown"], "rationale": "drops CI"}],
        "fetched": "full-text"})
    j = OpenRouterFidelityJudge("k", "m", post=_post_returning(content))
    assert isinstance(j, FidelityJudge)
    out = j.judge("title", "abstract", [{"claim_id": "c_1"}])
    assert out["headline_claims"][0]["verdict"] == "overclaim"
    assert "fetched" in out


def test_network_error_raises_unreachable():
    def boom(url, headers, payload):
        raise OSError("down")
    j = OpenRouterFidelityJudge("k", "m", post=boom)
    with pytest.raises(FidelityUnreachable):
        j.judge("t", "a", [{"claim_id": "c_1"}])


def test_unparseable_body_returns_none():
    j = OpenRouterFidelityJudge("k", "m", post=_post_returning("not json {"))
    assert j.judge("t", "a", [{"claim_id": "c_1"}]) is None
