import json
import pytest

from living_evidence.tools.normalize.vocab import Vocab
from living_evidence.tools.normalize.normalizer import NormalizerUnreachable
from living_evidence.agent.anthropic_client import AnthropicFieldNormalizer, _ENDPOINT


def _vocab(tmp_path):
    (tmp_path / "outcomes.json").write_text(
        '[{"code":"MACE","label":"Major adverse cardiovascular events","synonyms":["MACE"]}]',
        encoding="utf-8")
    return Vocab.load("outcomes", root=tmp_path)


def _post_returning(text):
    def post(url, headers, payload):
        return json.dumps({"content": [{"type": "text", "text": text}]}).encode()
    return post


def test_endpoint_is_anthropic_messages_api():
    assert _ENDPOINT == "https://api.anthropic.com/v1/messages"


def test_parses_code_verdict(tmp_path):
    v = _vocab(tmp_path)
    n = AnthropicFieldNormalizer("k", "claude-sonnet-4-6",
        post=_post_returning('{"code":"MACE","confidence":0.9,"proposed_new":null}'))
    out = n.normalize("major adverse cardiac events", "outcomes", v)
    assert out["code"] == "MACE" and out["confidence"] == 0.9 and out["proposed_new"] is None


def test_sends_anthropic_style_headers_and_system_field(tmp_path):
    v = _vocab(tmp_path)
    seen = {}
    def post(url, headers, payload):
        seen["url"] = url
        seen["headers"] = headers
        seen["body"] = json.loads(payload)
        return json.dumps({"content": [{"type": "text",
                          "text": '{"code":null,"confidence":0,"proposed_new":null}'}]}).encode()
    n = AnthropicFieldNormalizer("secret-key", "claude-sonnet-4-6", post=post)
    n.normalize("x", "outcomes", v)
    assert seen["url"] == _ENDPOINT
    assert seen["headers"]["x-api-key"] == "secret-key"
    assert seen["headers"]["anthropic-version"]
    assert "Authorization" not in seen["headers"]      # Anthropic uses x-api-key, not Bearer
    assert "system" in seen["body"]                    # top-level field, not a message
    assert all(m["role"] != "system" for m in seen["body"]["messages"])


def test_network_error_raises_unreachable(tmp_path):
    v = _vocab(tmp_path)
    def boom(url, headers, payload):
        raise OSError("down")
    n = AnthropicFieldNormalizer("k", "claude-sonnet-4-6", post=boom)
    with pytest.raises(NormalizerUnreachable):
        n.normalize("x", "outcomes", v)


def test_unparseable_raises_unreachable(tmp_path):
    v = _vocab(tmp_path)
    n = AnthropicFieldNormalizer("k", "claude-sonnet-4-6", post=_post_returning("not json"))
    with pytest.raises(NormalizerUnreachable):
        n.normalize("x", "outcomes", v)
