"""Study context card, decisions-only judge and table headings (2026-12-15)."""
import json

import pytest

from living_evidence.agent.dual_extractor import (
    DualExtractorReconciler, _json_value, apply_judge_decisions,
)
from living_evidence.agent.openrouter_extractor import LABEL_RULES
from living_evidence.tools.cost.estimate import estimate_extraction
from living_evidence.tools.extract.chunks import (
    plan_chunks, study_context_source, table_header_for_chunk,
)
from living_evidence.tools.extract.extractor import ExtractorUnreachable

PAPER = (
    "## Methods\n\n"
    "Adults with type 2 diabetes who started semaglutide were compared with "
    "propensity-matched non-users of any GLP-1 RA.\n\n"
    "## Results\n\n"
    "Compared with the control group, the HR for thyroid cancer was 1.20 "
    "(95% CI 0.90-1.60)."
)
CARD = {"population": "Adults with type 2 diabetes",
        "exposure_groups": [{"name": "semaglutide", "definition": "new users"}],
        "comparator_groups": [{"name": "control group",
                               "definition": "propensity-matched non-users of any GLP-1 RA"}]}


def _draft(comparator_label: str, comparator_quote: str) -> dict:
    return {
        "frame": "PICO",
        "claim_relevance": {"disposition": "protocol_specific", "reason": "in scope"},
        "population": {"label": "Adults with type 2 diabetes",
                       "quote": "Adults with type 2 diabetes", "confidence": 0.9},
        "intervention": {"label": "Semaglutide", "quote": "semaglutide", "confidence": 0.9},
        "comparator": {"label": comparator_label, "quote": comparator_quote,
                       "confidence": 0.9},
        "outcome": {"label": "Thyroid cancer", "quote": "thyroid cancer", "confidence": 0.9},
        "finding": {"effect": "HR", "value": 1.2, "ci": [0.9, 1.6], "direction": "null",
                    "quote": "the HR for thyroid cancer was 1.20 (95% CI 0.90-1.60)"},
    }


VAGUE = _draft("Control group", "the control group")
CLEAR = _draft("No GLP-1 RA use (propensity-matched non-users)",
               "propensity-matched non-users of any GLP-1 RA")
DECISION = {"claims": [{"from": ["A1", "B1"], "base": "A1",
                        "take": {"comparator": "B1"}, "review": []}],
            "drop": []}


def _resp(content) -> bytes:
    text = content if isinstance(content, str) else json.dumps(content)
    return json.dumps({"choices": [{"message": {"content": text}}],
                       "usage": {"prompt_tokens": 10, "completion_tokens": 5}}).encode()


class _Models:
    """Fake OpenRouter: answers by model id and records every request."""

    def __init__(self, judge=DECISION, card=CARD, card_fails=False):
        self.judge, self.card, self.card_fails = judge, card, card_fails
        self.requests: list[dict] = []

    def post(self, _url, _headers, body):
        payload = json.loads(body)
        self.requests.append(payload)
        model = payload["model"]
        if model == "ctx":
            if self.card_fails:
                raise OSError("card service down")
            return _resp(self.card)
        if model == "judge":
            return _resp(self.judge)
        return _resp([VAGUE] if model == "a" else [CLEAR])

    def by_model(self, model):
        return [r for r in self.requests if r["model"] == model]


def _extractor(models, **kwargs):
    return DualExtractorReconciler("k", "a", "b", "judge", post=models.post,
                                   sleep=lambda _s: None, **kwargs)


# --- reading context helpers -------------------------------------------------

def _long_table_text(rows: int = 80) -> str:
    lines = ["Table 2", "Cancer risk by outcome",
             "Outcome | Events | HR (95% CI)", "Group | n | n"]
    lines += [f"Outcome {i} | {i * 3} | 1.{i:02d} (0.90-1.{i + 10:02d})" for i in range(rows)]
    return "## Results\n\nIntro sentence.\n\n" + "\n".join(lines) + "\n\n## Discussion\n\nEnd."


def test_chunk_starting_inside_a_long_table_gets_its_heading():
    text = _long_table_text()
    plan = plan_chunks(text, max_chars=900, overlap_chars=100, max_chunks=40)
    inside = [c for c in plan.chunks if table_header_for_chunk(text, c)]
    assert inside, "a later piece of the table should carry the heading"
    header = table_header_for_chunk(text, inside[0])
    assert header.splitlines()[:4] == ["Table 2", "Cancer risk by outcome",
                                       "Outcome | Events | HR (95% CI)", "Group | n | n"]
    assert "Outcome 0 |" not in header
    assert table_header_for_chunk(text, plan.chunks[0]) is None
    # The chunk itself is unchanged, so quotes still map to the source.
    assert all(c.text == text[c.start_char:c.end_char] for c in plan.chunks)


def test_study_context_source_keeps_abstract_and_methods_only():
    text = ("# Results of a nationwide cohort\n\n## Abstract\n\nShort abstract.\n\n"
            "## 1. Introduction\n\nOther studies found HR 2.0.\n\n"
            "### 1.1. Background\n\nMore literature.\n\n"
            "## 2. Methods\n\nNew users of drug X versus non-users.\n\n"
            "## 3. Results\n\nHR 1.2.\n\n## 4. Discussion\n\nText.")
    source = study_context_source(text)
    assert "Short abstract." in source and "New users of drug X" in source
    assert "Other studies" not in source and "More literature" not in source
    assert "HR 1.2" not in source and "Discussion" not in source
    assert source.startswith("# Results of a nationwide cohort")   # title kept
    assert study_context_source("no headings at all " * 5000, max_chars=100) == \
        ("no headings at all " * 5000)[:100]


def test_study_context_source_reads_past_a_structured_abstracts_results():
    # PDF text shows the abstract's own "Results" line as a heading. Stopping there
    # sent the card step a title page alone (frozen run 2026-12-19, one paper failed).
    text = ("# Drug X and cancer\n\nAuthors and licence.\n\n## Abstract\n\n"
            "## BACKGROUND\n\nWhy we asked.\n\n## RESULTS\n\nAbstract result.\n\n"
            "## Introduction\n\nOther studies found HR 2.0.\n\n"
            "## Methods\n\nNew users of drug X versus non-users.\n\n### Study Population\n\nAdults.\n\n"
            "## Results\n\nHR 1.2 in the paper.\n\n## Discussion\n\nText.")
    source = study_context_source(text)
    assert "New users of drug X" in source and "Adults." in source
    assert "Abstract result." in source                      # the abstract stays
    assert "Why we asked." not in source and "Other studies" not in source
    assert "HR 1.2 in the paper" not in source and "Discussion" not in source


def test_study_context_source_still_stops_at_the_papers_own_results():
    # Methods printed after the Results (one Results heading): stop as before.
    methods_last = ("# T\n\n## Abstract\n\nA.\n\n## Results\n\nHR 1.2.\n\n"
                    "## Discussion\n\nD.\n\n## Methods\n\nCohort.")
    assert "HR 1.2" not in study_context_source(methods_last)
    assert "Cohort." not in study_context_source(methods_last)
    # A second Results heading with no Methods heading between them: stop at the first.
    appendix = ("# T\n\n## Methods\n\nCohort.\n\n## Results\n\nHR 1.2.\n\n"
                "## Supplementary methods\n\nS.\n\n## Results\n\nHR 1.3.")
    source = study_context_source(appendix)
    assert "Cohort." in source and "HR 1.2" not in source and "HR 1.3" not in source


# --- applying judge decisions --------------------------------------------------

def test_decisions_take_whole_fields_from_the_other_draft():
    claims, notes = apply_judge_decisions(DECISION, [VAGUE], [CLEAR])
    assert len(claims) == 1
    assert claims[0]["comparator"] == CLEAR["comparator"]
    assert claims[0]["finding"] == VAGUE["finding"]
    assert notes["unaccounted"] == [] and notes["dropped"] == []


def test_dropped_drafts_go_and_unmentioned_drafts_stay_flagged():
    cited = _draft("Placebo", "the control group")
    decision = {"claims": [{"from": ["A1"], "base": "A1"}],
                "drop": [{"id": "B1", "reason": "estimate from a cited study"}]}
    claims, notes = apply_judge_decisions(decision, [VAGUE, cited], [CLEAR])
    assert notes["dropped"] == [{"id": "B1", "reason": "estimate from a cited study"}]
    assert notes["unaccounted"] == ["A2"]
    kept = claims[1]
    assert kept["comparator"]["label"] == "Placebo"
    assert {"comparator", "finding", "population"} <= set(kept["_review"])


def test_bad_references_are_flagged_not_trusted():
    stale = {**VAGUE, "_review": ["unresolved source quote: comparator", "finding"]}
    decision = {"claims": [{"from": ["A1", "Z9"], "base": "Z9",
                            "take": {"comparator": "B1"}, "review": ["outcome"]}]}
    claims, notes = apply_judge_decisions(decision, [stale], [CLEAR])
    assert notes["unknown_ids"] == ["Z9"]
    # B1 is not part of this claim, so its comparator is not taken.
    assert claims[0]["comparator"] == VAGUE["comparator"]
    assert "comparator" in claims[0]["_review"] and "outcome" in claims[0]["_review"]
    assert "unresolved source quote: comparator" not in claims[0]["_review"]
    assert notes["unaccounted"] == ["B1"]


@pytest.mark.parametrize("answer", [{"claims": "A1"}, "A1", 3])
def test_decisions_of_the_wrong_shape_are_refused(answer):
    with pytest.raises(TypeError):
        apply_judge_decisions(answer, [VAGUE], [CLEAR])


# --- the reconciler -------------------------------------------------------------

def test_decisions_judge_builds_claims_from_drafts_with_valid_anchors():
    models = _Models()
    final = _extractor(models).extract(PAPER, "GLP-1 RA and cancer", "Title")
    assert len(final) == 1
    assert final[0]["comparator"]["label"] == "No GLP-1 RA use (propensity-matched non-users)"
    comparator = [e for e in final[0]["_source_evidence"] if e["field"] == "comparator"]
    assert comparator and comparator[0]["valid"] is True
    judge = models.by_model("judge")[0]
    assert "Return only" not in judge["messages"][0]["content"]
    assert "Every draft id must appear exactly once" in judge["messages"][0]["content"]
    user = judge["messages"][1]["content"]
    assert '"A1"' in user and '"B1"' in user and "_source_evidence" not in user


def test_a_judge_answering_with_full_claims_is_still_used():
    models = _Models(judge=[CLEAR])
    final = _extractor(models).extract(PAPER, "scope", "Title")
    assert [c["comparator"]["label"] for c in final] == [CLEAR["comparator"]["label"]]


# The judge's reply of 2026-12-19 on a chunk with another study's results: reasoning
# first (with intervals in square brackets and a numbered reference), the answer after.
REASONED = (
    "Looking at the drafts, I need to group matching estimates.\n\n**Grouping analysis:**\n\n"
    "- A1 & B1: Same outcome (thyroid cancer, HR 1.20 [0.90-1.60]) \u2713\n"
    "- A2: the paper attributes this to Song et al. [14], {not this study}.\n\n"
    "```json\n"
    + json.dumps({"claims": [{"from": ["A1", "B1"], "base": "A1",
                              "take": {"comparator": "B1"}, "review": []}],
                  "drop": [{"id": "A2", "reason": "another study's finding"}]})
    + "\n```\n\nA2 is dropped as a cited result."
)


def test_the_answer_is_found_after_the_judges_reasoning():
    answer = _json_value(REASONED)
    assert answer["claims"][0]["from"] == ["A1", "B1"] and answer["drop"][0]["id"] == "A2"
    # unchanged: a bare answer, a fenced answer, an answer followed by prose
    assert _json_value(json.dumps(DECISION)) == DECISION
    assert _json_value("```json\n" + json.dumps(DECISION) + "\n```") == DECISION
    assert _json_value(json.dumps(DECISION) + "\n\nDone.") == DECISION
    assert _json_value("Here it is: " + json.dumps([CLEAR])) == [CLEAR]


@pytest.mark.parametrize("reply", [
    "I could not decide; see reference [14] and interval [0.58-0.68].",   # no answer at all
    'The first item would be {"from": ["A1"], "base": "A1"} but I stop here.',  # a fragment
    "Reasoning [1]. ```json\n{\"claims\": [{\"from\": [\"A1\"",                 # answer cut off
])
def test_a_reply_without_a_whole_answer_is_refused_not_guessed(reply):
    with pytest.raises(json.JSONDecodeError):
        _json_value(reply)


def test_a_judge_that_reasons_first_still_has_its_drops_applied():
    cited = _draft("Control group", "the control group")
    cited["finding"] = {**cited["finding"], "value": 0.81, "ci": [0.7, 0.94]}

    class Two(_Models):
        def post(self, url, headers, body):
            model = json.loads(body)["model"]
            if model == "a":
                self.requests.append(json.loads(body))
                return _resp([VAGUE, cited])
            return super().post(url, headers, body)

    models = Two(judge=REASONED)
    reconciler = _extractor(models)
    final = reconciler.extract(PAPER, "scope", "Title")
    assert [c["finding"]["value"] for c in final] == [1.2]            # the cited result is gone
    judge = [t for t in reconciler.last_trace if t["role"] == "judge"][0]
    assert judge["error"] is None and judge["decision_notes"]["dropped"][0]["id"] == "A2"


def test_an_unreadable_judge_reply_keeps_extractor_a_drafts_flagged():
    models = _Models(judge="I could not decide; see reference [14].")
    reconciler = _extractor(models)
    final = reconciler.extract(PAPER, "scope", "Title")
    assert len(final) == 1 and "comparator" in final[0]["_review"]     # A's draft, every field flagged
    assert [t for t in reconciler.last_trace if t["role"] == "judge"][0]["error"]


def test_rewrite_mode_keeps_the_previous_judge_request():
    models = _Models(judge=[CLEAR])
    _extractor(models, judge_mode="rewrite").extract(PAPER, "scope", "Title")
    user = models.by_model("judge")[0]["messages"][1]["content"]
    assert "Extractor A claims:" in user and "Reconcile into the final JSON array." in user


def test_study_context_card_is_read_beside_every_chunk_and_cached(tmp_path):
    models = _Models()
    extractor = _extractor(models, study_context=True, context_model="ctx")
    extractor.set_checkpoint_context(tmp_path / "chunks", "s_1")
    extractor.extract(PAPER, "scope", "Title")
    assert len(models.by_model("ctx")) == 1
    card_request = models.by_model("ctx")[0]["messages"][1]["content"]
    assert "Adults with type 2 diabetes who started semaglutide" in card_request
    assert "HR for thyroid cancer" not in card_request        # Results are not sent
    for model in ("a", "b", "judge"):
        user = models.by_model(model)[0]["messages"][1]["content"]
        assert "STUDY CONTEXT" in user and "propensity-matched non-users" in user
    assert LABEL_RULES in models.by_model("a")[0]["messages"][0]["content"]
    assert extractor.last_study_context == CARD

    before = len(models.requests)
    extractor.extract(PAPER, "scope", "Title")
    assert len(models.requests) == before                     # card and chunks reused
    assert any(t["role"] == "study_context" and t.get("checkpoint_reused")
               for t in extractor.last_trace)


def test_a_failed_card_fails_the_study_before_any_chunk_call(tmp_path):
    models = _Models(card_fails=True)
    extractor = _extractor(models, study_context=True, context_model="ctx")
    extractor.set_checkpoint_context(tmp_path / "chunks", "s_1")
    with pytest.raises(ExtractorUnreachable, match="study context card"):
        extractor.extract(PAPER, "scope", "Title")
    assert models.by_model("a") == []
    assert not (tmp_path / "chunks" / "_study_context.json").exists()


def test_extractors_see_the_table_heading_for_a_split_table():
    text = _long_table_text()
    models = _Models(judge={"claims": [], "drop": []})
    extractor = DualExtractorReconciler("k", "a", "b", "judge", post=models.post,
                                        max_chunk_chars=900, overlap_chars=100,
                                        max_chunks=40)
    # The fake drafts do not match this text; only the requests matter here.
    try:
        extractor.extract(text, "scope", "Title")
    except ExtractorUnreachable:
        pass
    users = [r["messages"][1]["content"] for r in models.by_model("a")]
    with_heading = [u for u in users if "TABLE HEADING" in u]
    assert with_heading and "Outcome | Events | HR (95% CI)" in with_heading[0]


@pytest.mark.parametrize("change", ["study_context", "judge_mode"])
def test_card_and_judge_mode_are_part_of_the_recipe(change):
    base = DualExtractorReconciler("k", "a", "b", "judge")
    other = (DualExtractorReconciler("k", "a", "b", "judge", study_context=True)
             if change == "study_context"
             else DualExtractorReconciler("k", "a", "b", "judge", judge_mode="rewrite"))
    assert base.extraction_signature("s", "t") != other.extraction_signature("s", "t")


def test_estimate_counts_cards_and_the_smaller_judge():
    prices = {"a": (1.0, 5.0), "b": (0.5, 3.0), "judge": (3.0, 15.0)}
    models = {"extractor_a": "a", "extractor_b": "b", "judge": "judge",
              "study_context": "a"}
    rewrite = estimate_extraction([10_000] * 10, models, prices, verify=False)
    decisions = estimate_extraction([10_000] * 10, models, prices, verify=False,
                                    judge_mode="decisions")
    with_card = estimate_extraction([10_000] * 10, models, prices, verify=False,
                                    judge_mode="decisions", study_context=True,
                                    context_chars=[9_000, 12_000])
    assert decisions["expected_usd"] < rewrite["expected_usd"]
    assert with_card["expected_usd"] > decisions["expected_usd"]
    assert with_card["calls"]["study_context"] == 2
    assert "not yet measured" in decisions["basis"]
