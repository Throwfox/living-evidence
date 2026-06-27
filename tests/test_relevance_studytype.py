"""Task 5: Relevance model carries judge-assigned study_class/study_design (Layer-2)."""
from __future__ import annotations

import json

from living_evidence.tools.schema.models import Relevance


def test_relevance_carries_optional_studytype():
    r = Relevance(relevant=True, study_class="preclinical_human", study_design=None)
    assert r.study_class == "preclinical_human"
    r2 = Relevance(relevant=True)
    assert r2.study_class is None
    assert r2.study_design is None


def test_relevance_studytype_round_trips_json():
    r = Relevance(relevant=True, study_class="observational", study_design="cohort",
                  confidence=0.85, reason="observational cohort study")
    d = json.loads(r.model_dump_json())
    assert d["study_class"] == "observational"
    assert d["study_design"] == "cohort"
    r2 = Relevance(**d)
    assert r2.study_class == "observational"
    assert r2.study_design == "cohort"


def _make_fake_post(verdict: dict):
    """Return a fake post callable that returns an OpenRouter-shaped response
    with the given verdict dict as the content."""
    def post(url: str, headers: dict, body: bytes) -> bytes:
        content = json.dumps(verdict)
        return json.dumps({
            "choices": [{"message": {"content": content}}]
        }).encode()
    return post


def test_openrouter_judge_emits_studyclass_on_verdict():
    """Judge returns study_class/study_design parsed from LLM response."""
    from living_evidence.agent.openrouter_judge import OpenRouterRelevanceJudge

    fake_post = _make_fake_post({
        "relevant": True,
        "confidence": 0.9,
        "reason": "cohort study on GLP-1",
        "study_class": "observational",
        "study_design": "cohort",
    })
    judge = OpenRouterRelevanceJudge("key", "model", post=fake_post)
    verdict = judge.judge("q", None, "Some paper", "abstract text")
    assert verdict.relevant is True
    assert verdict.study_class == "observational"
    assert verdict.study_design == "cohort"


def test_openrouter_judge_drops_invalid_studyclass():
    """Out-of-vocab study_class is silently dropped (set to None)."""
    from living_evidence.agent.openrouter_judge import OpenRouterRelevanceJudge

    fake_post = _make_fake_post({
        "relevant": True,
        "confidence": 0.8,
        "reason": "something",
        "study_class": "hallucinated_class_xyz",
        "study_design": "some_design",
    })
    judge = OpenRouterRelevanceJudge("key", "model", post=fake_post)
    verdict = judge.judge("q", None, "Paper", "abstract")
    assert verdict.relevant is True
    assert verdict.study_class is None  # dropped: invalid vocab
    assert verdict.study_design is None  # "some_design" not in STUDY_DESIGNS


def test_openrouter_judge_drops_invalid_studydesign():
    """Out-of-vocab study_design (e.g. deferred pharmacovigilance) is dropped to
    None while a valid study_class is kept."""
    from living_evidence.agent.openrouter_judge import OpenRouterRelevanceJudge

    fake_post = _make_fake_post({
        "relevant": True,
        "confidence": 0.8,
        "reason": "FAERS disproportionality study",
        "study_class": "observational",
        "study_design": "pharmacovigilance/disproportionality analysis",
    })
    judge = OpenRouterRelevanceJudge("key", "model", post=fake_post)
    verdict = judge.judge("q", None, "Paper", "abstract")
    assert verdict.study_class == "observational"  # valid class kept
    assert verdict.study_design is None            # invalid design dropped


def test_openrouter_judge_handles_missing_studyclass():
    """Judge returns None for study_class/study_design when LLM omits them."""
    from living_evidence.agent.openrouter_judge import OpenRouterRelevanceJudge

    fake_post = _make_fake_post({
        "relevant": False,
        "confidence": 0.95,
        "reason": "off-topic",
    })
    judge = OpenRouterRelevanceJudge("key", "model", post=fake_post)
    verdict = judge.judge("q", None, "Paper", "abstract")
    assert verdict.relevant is False
    assert verdict.study_class is None
    assert verdict.study_design is None
