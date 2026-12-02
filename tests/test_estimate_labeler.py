"""Two models label an estimate; a third settles disagreements."""
import json

import pytest

from living_evidence.agent.estimate_labeler import EstimateLabeler, LabelerUnreachable
from living_evidence.agent.json_chat import JsonChat

GOOD = {"analysis_type": "main", "adjustment": "fully_adjusted", "population_scope": "whole",
        "author_primary": True, "orientation": "as_listed", "reason": "primary Cox model"}
INPUTS = {"population": "Adults with type 2 diabetes", "intervention": "GLP-1 RA",
          "comparator": "DPP-4 inhibitors", "outcome": "thyroid cancer", "effect": "HR",
          "value": 1.2, "interval": [0.9, 1.6], "quote": "GLP-1 RA vs DPP-4i: HR 1.20 (0.90-1.60)"}


def _transport(answers):
    """Scripted model service: `answers` maps a model id to its reply, or to an exception."""
    calls = []

    def post(url, headers, body):
        model = json.loads(body)["model"]
        calls.append(model)
        answer = answers[model]
        if isinstance(answer, Exception):
            raise answer
        return json.dumps({"choices": [{"message": {"content": json.dumps(answer)},
                                        "finish_reason": "stop"}]}).encode()
    return post, calls


def _labeler(answers):
    post, calls = _transport(answers)
    chat = JsonChat("k", post=post, sleep=lambda _s: None, max_attempts=1)
    return EstimateLabeler(chat, "model/a", "model/b", "model/judge"), calls


def test_agreement_needs_no_judge():
    labeler, calls = _labeler({"model/a": GOOD, "model/b": {**GOOD, "reason": "worded differently"}})
    label = labeler.label(INPUTS)
    assert (label.analysis_type, label.adjustment, label.population_scope) == (
        "main", "fully_adjusted", "whole")
    assert label.author_primary is True and label.orientation == "as_listed"
    assert label.agreement == "agreed" and calls == ["model/a", "model/b"]


def test_disagreement_goes_to_the_judge():
    labeler, calls = _labeler({
        "model/a": GOOD, "model/b": {**GOOD, "analysis_type": "sensitivity"},
        "model/judge": {**GOOD, "analysis_type": "sensitivity"}})
    label = labeler.label(INPUTS)
    assert label.analysis_type == "sensitivity" and label.agreement == "judged"
    assert calls == ["model/a", "model/b", "model/judge"]


def test_one_model_down_leaves_the_other_answer_marked_single():
    labeler, _ = _labeler({"model/a": OSError("down"), "model/b": GOOD})
    label = labeler.label(INPUTS)
    assert label.analysis_type == "main" and label.agreement == "single"
    assert label.models == ["model/b"]


def test_both_models_down_is_an_error_not_a_label():
    labeler, _ = _labeler({"model/a": OSError("down"), "model/b": OSError("down")})
    with pytest.raises(LabelerUnreachable):
        labeler.label(INPUTS)


def test_judge_down_keeps_what_the_two_agree_on_and_marks_the_rest_unclear():
    labeler, _ = _labeler({
        "model/a": GOOD, "model/b": {**GOOD, "analysis_type": "subgroup", "author_primary": None},
        "model/judge": OSError("down")})
    label = labeler.label(INPUTS)
    assert label.agreement == "unresolved"
    assert label.analysis_type == "unclear" and label.author_primary is None
    assert label.adjustment == "fully_adjusted" and label.orientation == "as_listed"


def test_values_outside_the_allowed_sets_become_unclear():
    odd = {"analysis_type": "primary-ish", "adjustment": 3, "population_scope": None,
           "author_primary": "yes", "orientation": "A vs B"}
    labeler, _ = _labeler({"model/a": odd, "model/b": odd})
    label = labeler.label(INPUTS)
    assert (label.analysis_type, label.adjustment, label.population_scope, label.orientation) == (
        "unclear", "unclear", "unclear", "unclear")
    assert label.author_primary is None


def test_the_model_sees_the_extracted_fields_and_is_told_not_to_guess_direction():
    post, _ = _transport({"model/a": GOOD, "model/b": GOOD})
    seen = []

    def spy(url, headers, body):
        seen.append(json.loads(body))
        return post(url, headers, body)

    chat = JsonChat("k", post=spy, sleep=lambda _s: None)
    EstimateLabeler(chat, "model/a", "model/b", "model/judge").label(INPUTS)
    system, user = (m["content"] for m in seen[0]["messages"])
    assert "DPP-4 inhibitors" in user and "HR 1.20 (0.90-1.60)" in user
    assert "Do not guess" in system


def test_the_judge_settles_only_the_fields_the_reviewers_disagree_on():
    # Both reviewers read the ratio as listed; they differ only on adjustment.
    labeler, calls = _labeler({
        "model/a": GOOD, "model/b": {**GOOD, "adjustment": "partly_adjusted"},
        "model/judge": {**GOOD, "adjustment": "partly_adjusted", "orientation": "reversed",
                        "analysis_type": "sensitivity"}})
    label = labeler.label(INPUTS)
    assert label.adjustment == "partly_adjusted" and label.agreement == "judged"
    assert label.orientation == "as_listed"          # agreed by both, never overturned
    assert label.analysis_type == "main"
    assert calls == ["model/a", "model/b", "model/judge"]
