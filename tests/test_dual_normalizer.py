from living_evidence.agent.dual_normalizer import DualFieldNormalizer
from living_evidence.tools.normalize.normalizer import FieldNormalizer, FakeNormalizer
from living_evidence.tools.normalize.vocab import Vocab


def _v():
    return Vocab("interventions", None, {})


def test_is_field_normalizer():
    d = DualFieldNormalizer.from_normalizers(FakeNormalizer(), FakeNormalizer())
    assert isinstance(d, FieldNormalizer)


def test_agreement_returns_shared_code_with_avg_confidence():
    a = FakeNormalizer(by_label={"glp1": {"code": "glp1-ra", "confidence": 0.8, "proposed_new": None}})
    b = FakeNormalizer(by_label={"glp1": {"code": "glp1-ra", "confidence": 0.6, "proposed_new": None}})
    d = DualFieldNormalizer.from_normalizers(a, b)
    out = d.normalize("glp1", "interventions", _v())
    assert out["code"] == "glp1-ra"
    assert abs(out["confidence"] - 0.7) < 1e-9


def test_disagreement_defers_to_tiebreaker():
    a = FakeNormalizer(by_label={"x": {"code": "code-a", "confidence": 0.9, "proposed_new": None}})
    b = FakeNormalizer(by_label={"x": {"code": "code-b", "confidence": 0.9, "proposed_new": None}})
    tb = FakeNormalizer(by_label={"x": {"code": "code-tb", "confidence": 0.95, "proposed_new": None}})
    d = DualFieldNormalizer.from_normalizers(a, b, tiebreaker=tb)
    out = d.normalize("x", "interventions", _v())
    assert out["code"] == "code-tb"


def test_disagreement_no_tiebreaker_is_uncoded():
    a = FakeNormalizer(by_label={"x": {"code": "code-a", "confidence": 0.9, "proposed_new": None}})
    b = FakeNormalizer(by_label={"x": {"code": "code-b", "confidence": 0.9, "proposed_new": None}})
    d = DualFieldNormalizer.from_normalizers(a, b)
    out = d.normalize("x", "interventions", _v())
    assert out["code"] is None and out["proposed_new"] is None


def test_conflicting_proposals_defer_to_tiebreaker():
    # both return code=None but propose DIFFERENT new entries -> not agreement
    a = FakeNormalizer(by_label={"x": {"code": None, "confidence": 0.5,
                                       "proposed_new": {"code": "prop-a", "label": "a"}}})
    b = FakeNormalizer(by_label={"x": {"code": None, "confidence": 0.5,
                                       "proposed_new": {"code": "prop-b", "label": "b"}}})
    tb = FakeNormalizer(by_label={"x": {"code": "winner", "confidence": 0.9, "proposed_new": None}})
    d = DualFieldNormalizer.from_normalizers(a, b, tiebreaker=tb)
    assert d.normalize("x", "interventions", _v())["code"] == "winner"
    # no tiebreaker -> uncoded (run_normalize flags as unmapped), NOT a one-sided proposal
    d2 = DualFieldNormalizer.from_normalizers(a, b)
    out = d2.normalize("x", "interventions", _v())
    assert out["code"] is None and out["proposed_new"] is None


def test_real_init_delegates_via_injected_post():
    import json
    def post(url, headers, body):
        return json.dumps({"choices": [{"message": {"content":
            json.dumps({"code": "glp1-ra", "confidence": 0.9, "proposed_new": None})}}]}).encode()
    d = DualFieldNormalizer("k", a_model="m-a", b_model="m-b",
                            tiebreaker_model="m-tb", post=post)
    # both reviewers get the same canned code -> agreement
    assert d.normalize("glp1", "interventions", _v())["code"] == "glp1-ra"


def test_unreachable_propagates():
    import pytest
    from living_evidence.tools.normalize.normalizer import NormalizerUnreachable
    a = FakeNormalizer(raise_on={"x"})
    b = FakeNormalizer()
    d = DualFieldNormalizer.from_normalizers(a, b)
    with pytest.raises(NormalizerUnreachable):
        d.normalize("x", "interventions", _v())
