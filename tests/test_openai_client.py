import json
import pytest

from living_evidence.tools.normalize.vocab import Vocab
from living_evidence.tools.normalize.normalizer import NormalizerUnreachable
from living_evidence.agent.openai_client import OpenAIFieldNormalizer, _ENDPOINT


def _vocab(tmp_path):
    (tmp_path / "outcomes.json").write_text(
        '[{"code":"MACE","label":"Major adverse cardiovascular events","synonyms":["MACE"]}]',
        encoding="utf-8")
    return Vocab.load("outcomes", root=tmp_path)


def _post_returning(content):
    def post(url, headers, payload):
        return json.dumps({"choices": [{"message": {"content": content}}]}).encode()
    return post


def test_endpoint_is_openai_not_openrouter():
    assert _ENDPOINT == "https://api.openai.com/v1/chat/completions"


def test_parses_code_verdict(tmp_path):
    v = _vocab(tmp_path)
    n = OpenAIFieldNormalizer("k", "gpt-4.1",
        post=_post_returning('{"code":"MACE","confidence":0.9,"proposed_new":null}'))
    out = n.normalize("major adverse cardiac events", "outcomes", v)
    assert out["code"] == "MACE" and out["confidence"] == 0.9 and out["proposed_new"] is None


def test_sends_bearer_auth_header(tmp_path):
    v = _vocab(tmp_path)
    seen = {}
    def post(url, headers, payload):
        seen["url"] = url
        seen["headers"] = headers
        return json.dumps({"choices": [{"message": {"content": '{"code":null,"confidence":0,"proposed_new":null}'}}]}).encode()
    n = OpenAIFieldNormalizer("secret-key", "gpt-4.1", post=post)
    n.normalize("x", "outcomes", v)
    assert seen["url"] == _ENDPOINT
    assert seen["headers"]["Authorization"] == "Bearer secret-key"


def test_network_error_raises_unreachable(tmp_path):
    v = _vocab(tmp_path)
    def boom(url, headers, payload):
        raise OSError("down")
    n = OpenAIFieldNormalizer("k", "gpt-4.1", post=boom)
    with pytest.raises(NormalizerUnreachable):
        n.normalize("x", "outcomes", v)


def test_unparseable_raises_unreachable(tmp_path):
    v = _vocab(tmp_path)
    n = OpenAIFieldNormalizer("k", "gpt-4.1", post=_post_returning("not json"))
    with pytest.raises(NormalizerUnreachable):
        n.normalize("x", "outcomes", v)
