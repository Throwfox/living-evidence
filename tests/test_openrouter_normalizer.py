import json
from pathlib import Path
from living_evidence.tools.normalize.vocab import Vocab
from living_evidence.tools.normalize.normalizer import NormalizerUnreachable
from living_evidence.agent.openrouter_normalizer import OpenRouterFieldNormalizer


def _vocab(tmp_path):
    (tmp_path / "outcomes.json").write_text(
        '[{"code":"MACE","label":"Major adverse cardiovascular events","synonyms":["MACE"]}]',
        encoding="utf-8")
    return Vocab.load("outcomes", root=tmp_path)


def _post_returning(content):
    def post(url, headers, payload):
        return json.dumps({"choices": [{"message": {"content": content}}]}).encode()
    return post


def test_parses_code_verdict(tmp_path):
    v = _vocab(tmp_path)
    n = OpenRouterFieldNormalizer("k", "m",
        post=_post_returning('{"code":"MACE","confidence":0.9,"proposed_new":null}'))
    out = n.normalize("major adverse cardiac events", "outcomes", v)
    assert out["code"] == "MACE" and out["confidence"] == 0.9 and out["proposed_new"] is None


def test_parses_proposed_new(tmp_path):
    v = _vocab(tmp_path)
    content = '{"code":null,"confidence":0.4,"proposed_new":{"code":"crc-incidence","label":"Colorectal cancer incidence","synonyms":["CRC incidence"]}}'
    n = OpenRouterFieldNormalizer("k", "m", post=_post_returning(content))
    out = n.normalize("incident colorectal cancer", "outcomes", v)
    assert out["code"] is None and out["proposed_new"]["code"] == "crc-incidence"


def test_parses_json_object_with_trailing_text(tmp_path):
    v = _vocab(tmp_path)
    content = ("{\n  \"code\": \"MACE\",\n  \"confidence\": 0.9,\n"
               "  \"proposed_new\": null\n}\nThis is the closest canonical code.")
    n = OpenRouterFieldNormalizer("k", "m", post=_post_returning(content))
    out = n.normalize("major adverse cardiac events", "outcomes", v)
    assert out == {"code": "MACE", "confidence": 0.9, "proposed_new": None}


def test_parses_fenced_json_object_with_trailing_text(tmp_path):
    v = _vocab(tmp_path)
    content = ('```json\n{"code":"MACE","confidence":0.9,'
               '"proposed_new":null}\n```\nExplanation')
    n = OpenRouterFieldNormalizer("k", "m", post=_post_returning(content))
    out = n.normalize("major adverse cardiac events", "outcomes", v)
    assert out["code"] == "MACE"


def test_network_error_raises_unreachable(tmp_path):
    v = _vocab(tmp_path)
    def boom(url, headers, payload):
        raise OSError("down")
    n = OpenRouterFieldNormalizer("k", "m", post=boom)
    import pytest
    with pytest.raises(NormalizerUnreachable):
        n.normalize("x", "outcomes", v)


def test_unparseable_raises_unreachable(tmp_path):
    v = _vocab(tmp_path)
    n = OpenRouterFieldNormalizer("k", "m", post=_post_returning("not json"))
    import pytest
    with pytest.raises(NormalizerUnreachable):
        n.normalize("x", "outcomes", v)
