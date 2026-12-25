"""Prose and a table or figure print different numbers for one result.

The team's rule (2026-12-18): the prose number is the one to use, and both
numbers are kept on the claim so a later step can show that the paper disagrees
with itself. Nothing is rejected because of such a disagreement.
"""
import json

import pytest

from living_evidence.agent import openrouter_extractor, openrouter_verifier
from living_evidence.agent.dual_verifier import DualVerifier, _JUDGE_SYSTEM
from living_evidence.agent.openrouter_extractor import LABEL_RULES, OpenRouterClaimExtractor
from living_evidence.agent.openrouter_verifier import (
    OpenRouterClaimVerifier, _RESPONSE_FORMAT, _SYSTEM,
)
from living_evidence.tools.claims.hierarchy import hierarchy_identity
from living_evidence.tools.extract.claims import (
    _finding, same_printed_numbers, source_disagreement,
)
from living_evidence.tools.pipeline.extract_run import _verify_claim
from living_evidence.tools.schema.models import (
    Claim, Facet, Finding, SourceDisagreement,
)


def _claim(finding=None):
    return Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                 intervention=Facet(label="GLP-1 RA", quote="GLP-1 RA"),
                 outcome=Facet(label="Pancreatic cancer", quote="pancreatic cancer"),
                 population=Facet(label="Adults with type 2 diabetes"), content_key="ck_1",
                 finding=finding or Finding(effect="HR", value=0.85, ci=[0.75, 0.96],
                                            quote="HR 0.85, 95% CI 0.75-0.96"))


def _resp(verdict):
    return json.dumps({"choices": [{"message": {"content": json.dumps(verdict)}}]}).encode()


_TWO_NUMBERS = {"text_value": "0.85 (0.75-0.96)", "other_value": "0.86 (0.75-0.96)",
                "other_source": "Table 2"}
# The paper prints the claim's interval. A verified claim whose interval is printed
# nowhere is not passed (tests/test_printed_interval_rule.py).
_PAPER = "Pancreatic cancer: HR 0.85, 95% CI 0.75-0.96. Table 2 | 0.86 (0.75-0.96)"


# ---- the same number printed with more or fewer decimals is not a disagreement

@pytest.mark.parametrize("first, second, same", [
    ("0.67 (0.59-0.75)", "0.665 (0.593, 0.745)", True),      # rounded up
    ("0.66, 95% CI 0.59–0.75", "0.665 (0.593-0.745)", True),  # rounded down
    ("0.85 (0.75-0.96)", "0.85 (0.75 to 0.96)", True),       # other punctuation
    ("0.85 (0.75-0.96)", "0.86 (0.75-0.96)", False),         # another estimate
    ("0.85 (0.75-0.96)", "0.85 (0.75-0.69)", False),         # digits swapped
    ("0.85", "0.85 (0.75-0.96)", False),                     # not the same numbers
    ("no numbers", "0.85", False),
])
def test_same_printed_numbers(first, second, same):
    assert same_printed_numbers(first, second) is same


def test_a_note_needs_the_other_number_and_a_real_difference():
    kept = source_disagreement({**_TWO_NUMBERS, "other_quote": "0.86 (0.75-0.96)"},
                               noted_by="extractor")
    assert kept == SourceDisagreement(
        text_value="0.85 (0.75-0.96)", other_value="0.86 (0.75-0.96)",
        other_source="Table 2", other_quote="0.86 (0.75-0.96)", noted_by="extractor")
    assert source_disagreement(None, noted_by="extractor") is None
    assert source_disagreement({"text_value": "0.85"}, noted_by="extractor") is None
    assert source_disagreement({"text_value": None, "other_value": None, "other_source": None},
                               noted_by="verifier") is None
    assert source_disagreement({"text_value": "0.67 (0.59-0.75)",
                                "other_value": "0.665 (0.593-0.745)"}, noted_by="extractor") is None


# ---- extractor

def test_the_extractor_rule_says_prose_decides_and_both_numbers_are_kept():
    assert "12. When the prose and a table or figure" in LABEL_RULES
    assert "the prose decides" in LABEL_RULES and '"source_disagreement"' in LABEL_RULES
    assert "emit no second claim" in LABEL_RULES
    assert "0.67 and 0.665" in LABEL_RULES          # rounding is not a disagreement
    assert "Table read from the image" in LABEL_RULES  # figure readings count as figures


def test_the_rule_is_part_of_the_extraction_recipe():
    with_rules = OpenRouterClaimExtractor("k", "m", label_rules=True)
    assert with_rules.prompt_version == "claim-extraction-v11-all-outcomes"
    before = with_rules.extraction_signature("scope", "title")
    original = openrouter_extractor.LABEL_RULES
    try:
        openrouter_extractor.LABEL_RULES = original.replace("the prose decides", "the table decides")
        assert with_rules.extraction_signature("scope", "title") != before
    finally:
        openrouter_extractor.LABEL_RULES = original


def test_the_claim_builder_keeps_the_extractors_note_on_the_finding():
    finding = _finding({"effect": "HR", "value": 0.85, "ci": [0.75, 0.96],
                        "quote": "HR 0.85, 95% CI 0.75-0.96",
                        "source_disagreement": {**_TWO_NUMBERS, "other_quote": "0.86 (0.75-0.96)"}})
    assert finding.value == 0.85 and finding.ci == [0.75, 0.96]   # the prose number
    assert finding.source_disagreement.other_value == "0.86 (0.75-0.96)"
    assert finding.source_disagreement.noted_by == "extractor"
    plain = _finding({"effect": "HR", "value": 0.85, "ci": [0.75, 0.96], "quote": "q"})
    assert plain.source_disagreement is None


def test_the_note_does_not_change_a_claims_ids():
    plain = _claim()
    noted = _claim(plain.finding.model_copy(update={"source_disagreement": SourceDisagreement(
        **_TWO_NUMBERS, noted_by="verifier")}))
    assert hierarchy_identity(noted) == hierarchy_identity(plain)


# ---- verifier

def test_the_verifier_no_longer_prefers_tables_over_prose():
    for prompt in (_SYSTEM, _JUDGE_SYSTEM):
        assert "PREFER numbers in results" not in prompt and "Prefer numbers in results" not in prompt
        assert "the prose number is the reference" in prompt
        assert "not an extraction error" in prompt
        assert "a different result" in prompt and "MISMATCH" in prompt   # wrong-result numbers still fail
    schema = _RESPONSE_FORMAT["json_schema"]["schema"]
    for name in ("text_value", "other_value", "other_source"):
        assert schema["properties"][name] == {"type": ["string", "null"]}
        assert name in schema["required"]
    assert openrouter_verifier.PROMPT_VERSION == "claim-verification-v5-analysis-in-brief"


def test_the_verifier_returns_the_two_numbers_it_reported():
    verdict = {"status": "verified", "cause": "supported", "reason": "prose and Table 2 differ",
               "source_value": None, **_TWO_NUMBERS}
    v = OpenRouterClaimVerifier("k", "m", post=lambda u, h, b: _resp(verdict)).verify(
        _claim(), "src text")
    assert v["status"] == "verified"
    assert v["disagreement"]["text_value"] == "0.85 (0.75-0.96)"
    assert v["disagreement"]["other_value"] == "0.86 (0.75-0.96)"
    assert v["disagreement"]["noted_by"] == "verifier"


@pytest.mark.parametrize("extra", [
    {},                                                                    # an older reply
    {"text_value": None, "other_value": None, "other_source": None},       # nothing to report
    {"text_value": "0.67 (0.59-0.75)", "other_value": "0.665 (0.593-0.745)",
     "other_source": "Figure 2"},                                          # only rounding
])
def test_the_verifier_reports_nothing_without_a_real_difference(extra):
    verdict = {"status": "verified", "cause": "supported", "reason": "ok", "source_value": None,
               **extra}
    v = OpenRouterClaimVerifier("k", "m", post=lambda u, h, b: _resp(verdict)).verify(
        _claim(), "src text")
    assert v["status"] == "verified" and v["disagreement"] is None


def _dual(replies):
    """A DualVerifier whose models answer from `replies`, keyed by model name."""
    def post(u, h, b):
        return _resp(replies[json.loads(b)["model"]])
    return DualVerifier("k", "a", "b", "j", post=post, sleep=lambda _s: None)


def test_one_verifier_noticing_is_enough_when_the_two_agree_on_the_verdict():
    quiet = {"status": "verified", "cause": "supported", "reason": "ok", "source_value": None,
             "text_value": None, "other_value": None, "other_source": None}
    v = _dual({"a": quiet, "b": {**quiet, **_TWO_NUMBERS}}).verify(_claim(), "src text")
    assert v["status"] == "verified" and v["cause"] == "supported"
    assert v["disagreement"]["other_value"] == "0.86 (0.75-0.96)"


def test_the_note_survives_the_judge():
    quiet = {"status": "verified", "cause": "supported", "reason": "ok", "source_value": None,
             "text_value": None, "other_value": None, "other_source": None}
    wrong = {**quiet, "status": "mismatch", "cause": "model_error", "reason": "other subgroup",
             **_TWO_NUMBERS}
    v = _dual({"a": quiet, "b": wrong, "j": quiet}).verify(_claim(), "src text")
    assert v["status"] == "verified"                       # the judge's verdict
    assert v["disagreement"]["other_source"] == "Table 2"  # verifier B's note is kept


# ---- the note lands on the stored claim

class _Verifier:
    def __init__(self, verdict):
        self._verdict = verdict

    def verify(self, claim, source_text):
        return dict(self._verdict)


def test_a_verified_claim_gets_the_note_and_stays_verified():
    mark = source_disagreement(_TWO_NUMBERS, noted_by="verifier").model_dump()
    claim = _claim()
    checked, mismatched, technical = _verify_claim(claim, _PAPER, _Verifier({
        "status": "verified", "cause": "supported", "reason": "prose and Table 2 differ",
        "source_value": None, "disagreement": mark}))
    assert (mismatched, technical) == (False, False)
    assert checked.extraction_check.status == "verified"
    assert checked.extraction_check.cause == "supported"
    assert checked.review_reasons == claim.review_reasons   # the note sends nothing to review
    assert checked.finding.value == 0.85                    # the claim's own number is not touched
    assert checked.finding.source_disagreement.other_value == "0.86 (0.75-0.96)"
    assert checked.finding.source_disagreement.noted_by == "verifier"


def test_the_extractors_note_is_not_overwritten_by_the_verifiers():
    first = SourceDisagreement(text_value="0.85 (0.75-0.96)", other_value="0.58 (0.75-0.96)",
                               other_source="Figure 3", noted_by="extractor")
    claim = _claim(Finding(effect="HR", value=0.85, ci=[0.75, 0.96], quote="HR 0.85",
                           source_disagreement=first))
    mark = source_disagreement(_TWO_NUMBERS, noted_by="verifier").model_dump()
    checked, _mismatched, _technical = _verify_claim(claim, "source", _Verifier({
        "status": "verified", "cause": "supported", "reason": "ok", "source_value": None,
        "disagreement": mark}))
    assert checked.finding.source_disagreement == first


def test_no_note_means_the_finding_is_left_alone():
    claim = _claim()
    checked, _mismatched, _technical = _verify_claim(claim, "source", _Verifier({
        "status": "verified", "cause": "supported", "reason": "ok", "source_value": None}))
    assert checked.finding == claim.finding


def test_a_stored_claim_without_the_new_field_still_loads():
    old = _claim().model_dump(mode="json")
    del old["finding"]["source_disagreement"]
    assert Claim.model_validate(old).finding.source_disagreement is None


# ---- two things the first live check showed (made-up passage, 2026-12-18)

def test_verified_with_the_mismatch_cause_is_stored_as_supported():
    """Models said "verified / source_conflict" for a paper that disagrees with
    itself. That pair is not allowed, and the claim would have left the synthesis."""
    verdict = {"status": "verified", "cause": "source_conflict", "reason": "prose and table differ",
               "source_value": None, **_TWO_NUMBERS}
    v = OpenRouterClaimVerifier("k", "m", post=lambda u, h, b: _resp(verdict)).verify(
        _claim(), "src text")
    assert (v["status"], v["cause"]) == ("verified", "supported")
    checked, mismatched, _technical = _verify_claim(_claim(), _PAPER, _Verifier(v))
    assert mismatched is False and checked.extraction_check.cause == "supported"
    still = {**verdict, "status": "mismatch"}
    v = OpenRouterClaimVerifier("k", "m", post=lambda u, h, b: _resp(still)).verify(
        _claim(), "src text")
    assert (v["status"], v["cause"]) == ("mismatch", "source_conflict")   # a real mismatch keeps it


def test_a_note_about_another_result_is_not_put_on_this_claim():
    """A verifier reads a window of the paper and reported the pancreatic-cancer
    disagreement while checking a claim that carries another number."""
    other = _claim(Finding(effect="HR", value=0.79, ci=[0.66, 0.95], quote="HR 0.79"))
    mark = source_disagreement(_TWO_NUMBERS, noted_by="verifier").model_dump()
    checked, _mismatched, _technical = _verify_claim(other, "source", _Verifier({
        "status": "verified", "cause": "supported", "reason": "ok", "source_value": None,
        "disagreement": mark}))
    assert checked.finding.source_disagreement is None
    table_number = _claim(Finding(effect="HR", value=0.86, ci=[0.75, 0.96], quote="0.86 (0.75-0.96)"))
    checked, _mismatched, _technical = _verify_claim(table_number, "source", _Verifier({
        "status": "verified", "cause": "supported", "reason": "ok", "source_value": None,
        "disagreement": mark}))
    assert checked.finding.value == 0.86                               # not rewritten
    assert checked.finding.source_disagreement.text_value == "0.85 (0.75-0.96)"   # the number to prefer
