"""Offline protocol-switching regressions through the real agent adapters.

The injected model responses exercise request context, evidence retention,
relevance routing and durable caches; they do not measure live-model accuracy.
"""
import json

import pytest

import living_evidence.agent.dual_extractor as dual_module
import living_evidence.agent.openrouter_extractor as single_module
from living_evidence.agent.dual_extractor import DualExtractorReconciler
from living_evidence.agent.openrouter_extractor import OpenRouterClaimExtractor
from living_evidence.agent.openrouter_normalizer import OpenRouterFieldNormalizer
from living_evidence.tools.claim_policy import synthesis_route
from living_evidence.tools.extract.claims import build_claims
from living_evidence.tools.normalize.semantic_cache import attach_semantic_cache
from living_evidence.tools.normalize.vocab import Vocab
from living_evidence.tools.schema.models import Verification


PAPER = (
    "Adults with knee osteoarthritis received exercise or usual care. "
    "The primary outcome was pain: mean difference -2.0 (95% CI -3.0 to -1.0). "
    "Physical function was a secondary outcome: mean difference 8.0 "
    "(95% CI 4.0 to 12.0)."
)
FUNCTION_SCOPE = "Exercise versus usual care for physical function in knee osteoarthritis."
PAIN_SCOPE = "Exercise versus usual care for pain in knee osteoarthritis."


def _response(content):
    return json.dumps({"choices": [{"message": {"content": json.dumps(content)}}]}).encode()


def _post_for_protocol(calls):
    def post(_url, _headers, body):
        payload = json.loads(body)
        system, user = [m["content"] for m in payload["messages"]]
        # This contract check accompanies actual parsing, cache and routing
        # assertions below, rather than treating prompt text as model accuracy.
        assert "GLP-1" not in system and "cancer" not in system
        scope = user.split("Scope: ", 1)[1].split("\n\nTitle:", 1)[0]
        calls.append((payload["model"], scope))
        drafts = []
        for outcome, value, ci, quote, primary in (
            ("pain", -2.0, [-3.0, -1.0],
             "mean difference -2.0 (95% CI -3.0 to -1.0)", True),
            ("Physical function", 8.0, [4.0, 12.0],
             "mean difference 8.0 (95% CI 4.0 to 12.0)", False),
        ):
            relevant = outcome.casefold() in scope.casefold()
            drafts.append({
                "population": {"label": "Adults with knee osteoarthritis",
                               "quote": "Adults with knee osteoarthritis"},
                "intervention": {"label": "exercise", "quote": "exercise"},
                "comparator": {"label": "usual care", "quote": "usual care"},
                "outcome": {"label": outcome, "quote": outcome, "is_primary": primary},
                "finding": {"effect": "MD", "value": value, "ci": ci, "quote": quote},
                "claim_relevance": {
                    "disposition": "protocol_specific" if relevant else "out_of_scope",
                    "reason": "Compared against the outcome in the supplied protocol.",
                },
                "_review": [],
            })
        return _response(drafts)
    return post


def test_protocol_switch_reextracts_and_routes_secondary_paper_outcome(tmp_path):
    calls = []
    extractor = DualExtractorReconciler("test", "a", "b", "judge",
                                       post=_post_for_protocol(calls))
    extractor.set_checkpoint_context(tmp_path / "chunks", "s_knee")
    title = "Exercise in knee osteoarthritis"

    function_drafts = extractor.extract(PAPER, FUNCTION_SCOPE, title, study_type="rct")
    assert len(calls) == 3
    assert extractor.extract(PAPER, FUNCTION_SCOPE, title, study_type="rct") == function_drafts
    assert len(calls) == 3  # identical inputs resume from the durable checkpoint

    function_claims = build_claims("s_knee", function_drafts, scope=FUNCTION_SCOPE)
    by_outcome = {c.outcome.label: c for c in function_claims}
    assert by_outcome["pain"].outcome.is_primary is True
    assert by_outcome["Physical function"].outcome.is_primary is False
    assert by_outcome["Physical function"].relevance.judged_against == FUNCTION_SCOPE
    routes = {
        c.outcome.label: synthesis_route(c.model_copy(update={
            "extraction_check": Verification(status="verified", cause="supported"),
        }))[0]
        for c in function_claims
    }
    assert routes == {"pain": None, "Physical function": "quantitative"}
    assert all(c.evidence and all(e.valid for e in c.evidence) for c in function_claims)

    pain_drafts = extractor.extract(PAPER, PAIN_SCOPE, title, study_type="rct")
    assert len(calls) == 6
    pain_claims = build_claims("s_knee", pain_drafts, scope=PAIN_SCOPE)
    assert {c.outcome.label: c.relevance.disposition for c in pain_claims} == {
        "pain": "protocol_specific", "Physical function": "out_of_scope",
    }
    assert {c.outcome.label: c.outcome.is_primary for c in pain_claims} == {
        "pain": True, "Physical function": False,
    }
    assert {scope for _, scope in calls[:3]} == {FUNCTION_SCOPE}
    assert {scope for _, scope in calls[3:]} == {PAIN_SCOPE}


@pytest.mark.parametrize("changed", [
    "title", "study_type", "study_id", "extractor_prompt", "judge_prompt",
    "a_model", "b_model", "judge_model", "chunking",
])
def test_checkpoint_recomputes_when_other_request_inputs_or_prompts_change(
        tmp_path, monkeypatch, changed):
    calls = []
    extractor = DualExtractorReconciler("test", "a", "b", "judge",
                                       post=_post_for_protocol(calls))
    checkpoint_dir = tmp_path / "chunks"
    extractor.set_checkpoint_context(checkpoint_dir, "s_knee")
    title, study_type = "Exercise in knee osteoarthritis", "rct"
    extractor.extract(PAPER, FUNCTION_SCOPE, title, study_type=study_type)
    assert len(calls) == 3

    if changed == "title":
        title = "Corrected trial title"
    elif changed == "study_type":
        study_type = "primary"
    elif changed == "study_id":
        extractor.set_checkpoint_context(checkpoint_dir, "s_other")
    elif changed in {"a_model", "b_model"}:
        getattr(extractor, "_a" if changed == "a_model" else "_b")._model += "-next"
    elif changed == "judge_model":
        extractor._judge_model += "-next"
    elif changed == "chunking":
        extractor._max_chunk_chars += 1
    else:
        attr = "_EXTRACTOR_PROMPT_VERSION" if changed == "extractor_prompt" else "_JUDGE_PROMPT_VERSION"
        monkeypatch.setattr(dual_module, attr, getattr(dual_module, attr) + "-next")

    extractor.extract(PAPER, FUNCTION_SCOPE, title, study_type=study_type)
    assert len(calls) == 6
    extractor.extract(PAPER, FUNCTION_SCOPE, title, study_type=study_type)
    assert len(calls) == 6
    assert all(t.get("checkpoint_reused") for t in extractor.last_trace)


@pytest.mark.parametrize("kind", ["single", "dual"])
@pytest.mark.parametrize("changed", [
    "scope", "title", "study_type", "model", "prompt", "max_chunk_chars",
    "overlap_chars", "max_chunks",
])
def test_public_extraction_signature_is_stable_and_invalidates_recipe_changes(
        monkeypatch, kind, changed):
    def forbid(*_args):
        raise AssertionError("Computing a recipe signature must not call a model")

    def create(key):
        if kind == "single":
            return OpenRouterClaimExtractor(key, "a", post=forbid)
        return DualExtractorReconciler(key, "a", "b", "judge", post=forbid)

    extractor, other_credentials = create("first-key"), create("replacement-key")
    inputs = {"scope": FUNCTION_SCOPE, "title": "Exercise trial", "study_type": "rct"}
    original = extractor.extraction_signature(**inputs)
    assert len(original) == 64
    assert original == other_credentials.extraction_signature(**inputs)
    assert original == extractor.extraction_signature(**inputs)
    if changed in inputs:
        inputs[changed] += " changed"
    elif changed == "model":
        if kind == "single":
            extractor._model = "new-model"
        else:
            extractor._judge_model = "new-judge"
    elif changed == "prompt":
        monkeypatch.setattr(single_module, "PROMPT_VERSION", "next-extraction-prompt")
    else:
        setattr(extractor, "_" + changed, getattr(extractor, "_" + changed) + 1)
    assert extractor.extraction_signature(**inputs) != original


def test_non_cancer_normalization_reuses_only_matching_prompt_version(tmp_path):
    vocab_root = tmp_path / "vocab"
    vocab_root.mkdir()
    (vocab_root / "outcomes.json").write_text(json.dumps([
        {"code": "physical-function", "label": "Physical function", "synonyms": []},
    ]), encoding="utf-8")
    vocab = Vocab.load("outcomes", root=vocab_root)
    calls = []

    def post(_url, _headers, body):
        payload = json.loads(body)
        system, user = [m["content"] for m in payload["messages"]]
        assert "GLP-1" not in system and "cancer" not in system
        assert "physical-function: Physical function" in user
        assert "physical functioning" in user
        calls.append(payload["model"])
        return _response({"code": "physical-function", "confidence": .95, "proposed_new": None})

    def run(run_id, *, legacy=False):
        inner = OpenRouterFieldNormalizer("test", "mapper", post=post)
        if legacy:
            inner.prompt_version = "field-normalization-v2"
        cached = attach_semantic_cache(
            inner, store=tmp_path / "store", run_id=run_id,
            vocabulary={"version": "v1", "fingerprint": "physical-function-v1"})
        result = cached.normalize("physical functioning", "outcomes", vocab)
        assert result["code"] == "physical-function"
        return cached.metrics[-1]["cache_disposition"]

    assert run("legacy", legacy=True) == "miss"
    assert run("current") == "miss"  # old domain-specific prompt results are not reused
    assert run("current-again") == "persistent_hit"
    assert calls == ["mapper", "mapper"]
