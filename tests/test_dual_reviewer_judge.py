import json
import pytest

from living_evidence.agent.dual_reviewer_judge import DualReviewerRelevanceJudge
from living_evidence.tools.find.relevance import JudgeUnreachable, RelevanceJudge
from living_evidence.tools.schema.models import Relevance


def _completion(content: str) -> bytes:
    return json.dumps({"choices": [{"message": {"content": content}}]}).encode()


def _verdict(relevant: bool, conf: float, reason: str,
             study_class: str | None = None,
             study_design: str | None = None) -> str:
    d: dict = {"relevant": relevant, "confidence": conf, "reason": reason}
    if study_class is not None:
        d["study_class"] = study_class
    if study_design is not None:
        d["study_design"] = study_design
    return json.dumps(d)


def _router(verdicts: dict):
    """Return a fake `post` that picks a verdict by the request body's model id.

    `verdicts` maps model-id -> (relevant, confidence, reason[, study_class[, study_design]]).
    """
    def post(url, headers, body):
        model = json.loads(body)["model"]
        row = verdicts[model]
        rel, conf, reason = row[0], row[1], row[2]
        sc = row[3] if len(row) > 3 else None
        sd = row[4] if len(row) > 4 else None
        return _completion(_verdict(rel, conf, reason, sc, sd))
    return post


A = "anthropic/claude-haiku-4.5"
B = "google/gemini-3-flash-preview"
TB = "anthropic/claude-sonnet-4.6"


def _judge(post, tiebreaker_model=TB, tiebreaker_enabled=True):
    return DualReviewerRelevanceJudge(
        api_key="k", reviewer_a_model=A, reviewer_b_model=B,
        tiebreaker_model=tiebreaker_model, tiebreaker_enabled=tiebreaker_enabled, post=post)


def test_both_agree_relevant_returns_relevant():
    post = _router({A: (True, 0.9, "a-yes"), B: (True, 0.8, "b-yes")})
    v = _judge(post).judge("q", "scope", "title", "abs")
    assert isinstance(v, Relevance)
    assert v.relevant is True
    assert v.confidence == pytest.approx(0.85)   # averaged
    assert "a-yes" in v.reason and "b-yes" in v.reason
    assert v.judged_against == "scope"


def test_both_agree_irrelevant_returns_irrelevant():
    post = _router({A: (False, 0.7, "a-no"), B: (False, 0.9, "b-no")})
    v = _judge(post).judge("q", "scope", "t", "a")
    assert v.relevant is False
    assert v.confidence == pytest.approx(0.8)


def test_disagreement_uses_tiebreaker_verdict():
    post = _router({A: (True, 0.9, "a-yes"), B: (False, 0.9, "b-no"), TB: (False, 0.95, "tb-no")})
    v = _judge(post).judge("q", "scope", "t", "a")
    assert v.relevant is False                    # tiebreaker wins
    assert v.confidence == 0.95
    assert "tb-no" in v.reason
    assert "a=True" in v.reason.lower() or "a=true" in v.reason.lower()
    assert [x["role"] for x in v.decision_trace] == [
        "reviewer_a", "reviewer_b", "tiebreaker"]
    tb = v.decision_trace[-1]
    assert tb["tiebreak_input"]["reviewer_a"]["relevant"] is True
    assert tb["tiebreak_input"]["reviewer_b"]["relevant"] is False
    assert tb["output"]["relevant"] is False


def test_tiebreaker_prompt_receives_both_reviewer_decisions():
    captured = {}

    def post(url, headers, body):
        payload = json.loads(body)
        model = payload["model"]
        if model == TB:
            captured.update(payload)
            return _completion(_verdict(False, 0.95, "tb-no"))
        if model == A:
            return _completion(_verdict(True, 0.9, "a-yes"))
        return _completion(_verdict(False, 0.8, "b-no"))

    _judge(post).judge("q", "scope", "title", "abstract")
    prompt = captured["messages"][1]["content"]
    assert "Prior reviewer decisions to adjudicate" in prompt
    assert '"reviewer_a"' in prompt and '"reviewer_b"' in prompt
    assert '"a-yes"' in prompt and '"b-no"' in prompt


def test_disagreement_no_tiebreaker_is_unsure_failopen():
    post = _router({A: (True, 0.9, "a-yes"), B: (False, 0.9, "b-no")})
    v = _judge(post, tiebreaker_enabled=False).judge("q", "scope", "t", "a")
    assert v.relevant is None                     # unsure -> pipeline fail-open keeps
    assert "disagree" in v.reason.lower()


def test_reviewer_unreachable_propagates():
    def post(url, headers, body):
        model = json.loads(body)["model"]
        if model == B:
            raise OSError("down")
        return _completion(_verdict(True, 0.9, "a-yes"))
    judge = _judge(post)
    with pytest.raises(JudgeUnreachable):
        judge.judge("q", "scope", "t", "a")
    assert [x["role"] for x in judge.last_trace] == ["reviewer_a", "reviewer_b"]
    assert judge.last_trace[0]["outcome"] == "success"
    assert judge.last_trace[1]["outcome"] == "network_error"


def test_satisfies_protocol():
    post = _router({A: (True, 0.9, "x"), B: (True, 0.9, "y")})
    assert isinstance(_judge(post), RelevanceJudge)


# ---------------------------------------------------------------------------
# Task-fix tests: DualReviewerRelevanceJudge must forward study_class/study_design
# ---------------------------------------------------------------------------

def test_agreement_with_class_consensus_forwards_class():
    post = _router({
        A: (True, 0.9, "a-yes", "observational", "cohort"),
        B: (True, 0.8, "b-yes", "observational", "cohort"),
    })
    v = _judge(post).judge("q", "scope", "title", "abs")
    assert (v.study_class, v.study_design, v.flags) == ("observational", "cohort", [])
    # The audit trail survives the consensus change.
    assert v.decision_trace
    assert A in v.model and B in v.model


def test_class_disagreement_leaves_class_unresolved_and_flags():
    post = _router({
        A: (True, 0.9, "a-yes", "preclinical_human", "cohort"),
        B: (True, 0.8, "b-yes", "observational", "case_control"),
    })
    v = _judge(post).judge("q", "scope", "title", "abs")
    assert v.relevant is True
    assert v.study_class is None and v.study_design is None
    assert any("study class" in f for f in v.flags)


def test_one_reviewer_abstaining_on_class_defers_to_the_other():
    post = _router({A: (True, 0.9, "a", None, None), B: (True, 0.9, "b", "synthesis", "meta_analysis")})
    v = _judge(post).judge("q", "scope", "t", "a")
    assert v.study_class == "synthesis" and v.study_design == "meta_analysis" and v.flags == []


def test_same_class_different_design_flags_design_only():
    post = _router({A: (True, 0.9, "a", "synthesis", "narrative_review"),
                    B: (True, 0.9, "b", "synthesis", "systematic_review")})
    v = _judge(post).judge("q", "scope", "t", "a")
    assert v.study_class == "synthesis" and v.study_design is None
    assert any("study design" in f for f in v.flags)


def test_tiebreak_forwards_study_class_from_tiebreaker():
    """On disagreement, the returned verdict carries the tiebreaker's study_class."""
    post = _router({
        A: (True,  0.9, "a-yes", "observational",     "cohort"),
        B: (False, 0.9, "b-no",  "non_research",      None),
        TB: (False, 0.95, "tb-no", "preclinical_human", "rct"),
    })
    v = _judge(post).judge("q", "scope", "t", "a")
    assert v.relevant is False
    assert v.study_class == "preclinical_human"
    assert v.study_design == "rct"
