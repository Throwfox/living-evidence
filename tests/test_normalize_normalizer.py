from pathlib import Path
from living_evidence.tools.normalize.normalizer import FakeNormalizer, FieldNormalizer, NormalizerUnreachable
from living_evidence.tools.normalize.vocab import Vocab


def test_fake_returns_keyed_verdict(tmp_path):
    (tmp_path / "outcomes.json").write_text('[]', encoding="utf-8")
    v = Vocab.load("outcomes", root=tmp_path)
    fn = FakeNormalizer(by_label={"MACE": {"code": "MACE", "confidence": 0.95, "proposed_new": None}},
                        default={"code": None, "confidence": 0.0, "proposed_new": None})
    assert fn.normalize("MACE", "outcomes", v)["code"] == "MACE"
    assert fn.normalize("something else", "outcomes", v)["code"] is None
    assert isinstance(fn, FieldNormalizer)   # runtime_checkable Protocol


def test_fake_can_raise_unreachable(tmp_path):
    (tmp_path / "outcomes.json").write_text('[]', encoding="utf-8")
    v = Vocab.load("outcomes", root=tmp_path)
    fn = FakeNormalizer(raise_on={"boom"})
    import pytest
    with pytest.raises(NormalizerUnreachable):
        fn.normalize("boom", "outcomes", v)
