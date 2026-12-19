"""A verified claim whose confidence interval the paper does not print is not
passed (2026-12-19: two verifiers accepted 9 such claims in the 94-paper run)."""
from types import SimpleNamespace

import pytest

from living_evidence.tools.extract.chunks import interval_printed
from living_evidence.tools.pipeline.extract_run import (
    PRINTED_INTERVAL_RULE, _hold_unprinted_interval, _verify_claim,
)
from living_evidence.tools.schema.models import Claim, Facet, Finding

PAPER = (
    "GLP-1RA vs. DPP-4i HR range from 0.78 [0.60\u20131.01] to 0.93 [0.83\u20131.04].\n"
    "Semaglutide versus SGLT2i: lower risk of MALOs (aHR, 0.73; 95% CI 0.60\u20130.88).\n"
    "Semaglutide versus DPP-4i: (aHR, 0.72; 95% CI 0.56\u20130.86).\n"
    "Progression or death [HR (95% CI): .63 (.58\u2013.68)].\n"
    "Risk difference | (95% CI) | \u22126.9% (\u22127.7%, \u22126.1%)\n"
    "Lancet style: hazard ratio 0\u00b785 (95% CI 0\u00b775 to 0\u00b796).\n"
    "Thyroid cancer | 1.20 | 0.90 | 1.60 |\n"
)


def finding(value, ci):
    return SimpleNamespace(value=value, ci=ci)


@pytest.mark.parametrize("value, ci", [
    (0.73, [0.6, 0.88]),          # trailing zero left out by the extractor
    (0.63, [0.58, 0.68]),         # printed without the leading zero
    (-0.069, [-0.077, -0.061]),   # printed as percentages
    (0.85, [0.75, 0.96]),         # middle dot as the decimal point
    (1.2, [0.9, 1.6]),            # table cells
])
def test_an_interval_the_paper_prints_is_found(value, ci):
    assert interval_printed(finding(value, ci), PAPER) is True


@pytest.mark.parametrize("value, ci", [
    (0.855, [0.715, 1.02]),       # the average of a printed range
    (0.73, [0.56, 0.95]),         # bounds from the neighbouring comparison, upper bound wrong
    (0.69, [0.61, 0.78]),         # numbers put on a conclusion sentence
    (0.72, [0.86, 0.56]),         # the paper prints these bounds the other way round
])
def test_an_interval_the_paper_does_not_print_is_not_found(value, ci):
    assert interval_printed(finding(value, ci), PAPER) is False


def test_nothing_to_check_without_an_interval_or_a_source():
    assert interval_printed(finding(0.73, None), PAPER) is None
    assert interval_printed(finding(0.73, [0.6, None]), PAPER) is None
    assert interval_printed(finding(0.73, [0.6, 0.88]), "") is None
    assert interval_printed(None, PAPER) is None


# ---- the rule on the stored verdict

def _claim(value=0.73, ci=(0.6, 0.88)):
    return Claim(claim_id="c_1", study_id="s_1", frame="PICO", content_key="ck_1",
                 population=Facet(label="Adults with type 2 diabetes"),
                 intervention=Facet(label="Semaglutide", quote="Semaglutide"),
                 comparator=Facet(label="SGLT2i", quote="SGLT2i"),
                 outcome=Facet(label="MALO", quote="MALOs"),
                 finding=Finding(effect="aHR", value=value,
                                 ci=None if ci is None else list(ci), quote="aHR"))


class _Verifier:
    def __init__(self, **verdict):
        self._verdict = {"source_value": None, **verdict}

    def verify(self, claim, source_text):
        return dict(self._verdict, _meta={"backend": "openrouter_dual", "model": "a | b",
                                          "attempts": 2, "failure_type": None,
                                          "call_trace": [{"role": "verifier", "prompt_version": "v"}]})


ACCEPTED = _Verifier(status="verified", cause="supported", reason="the sentence supports it")


def test_a_verified_claim_with_a_printed_interval_stays_verified():
    checked, mismatched, technical = _verify_claim(_claim(), PAPER, ACCEPTED)
    assert (checked.extraction_check.status, mismatched, technical) == ("verified", False, False)
    assert [e["role"] for e in checked.extraction_check.call_trace] == ["verifier"]


def test_a_verified_claim_with_an_interval_that_is_not_printed_is_not_passed():
    checked, mismatched, technical = _verify_claim(_claim(0.73, (0.56, 0.95)), PAPER, ACCEPTED)
    check = checked.extraction_check
    assert (check.status, check.cause) == ("unsupported", "source_not_found")
    assert (mismatched, technical) == (True, False)
    assert "0.56 to 0.95" in check.note and "is not printed" in check.note
    assert "the sentence supports it" in check.note            # what the verifiers said is kept
    assert checked.needs_review and any("not printed" in r for r in checked.review_reasons)
    last = check.call_trace[-1]
    assert (last["role"], last["rule"]) == ("printed_interval", PRINTED_INTERVAL_RULE)
    assert check.call_trace[0]["role"] == "verifier"           # the model calls stay on record
    assert check.prompt_version == "v"


def test_a_claim_without_an_interval_is_left_to_the_verifiers():
    checked, mismatched, _technical = _verify_claim(_claim(0.73, None), PAPER, ACCEPTED)
    assert checked.extraction_check.status == "verified" and mismatched is False


@pytest.mark.parametrize("status, cause", [("mismatch", "source_conflict"),
                                           ("unsupported", "missing_supplement")])
def test_a_verdict_that_already_rejects_keeps_its_own_reason(status, cause):
    rejected = _Verifier(status=status, cause=cause, reason="their reason")
    checked, _mismatched, _technical = _verify_claim(_claim(0.73, (0.56, 0.95)), PAPER, rejected)
    assert (checked.extraction_check.status, checked.extraction_check.cause) == (status, cause)
    assert checked.extraction_check.note == "their reason"
    assert all(e["role"] != "printed_interval" for e in checked.extraction_check.call_trace)


def test_the_rule_changes_only_verified_verdicts():
    verdict = {"status": "verified", "cause": "supported", "reason": "ok"}
    assert _hold_unprinted_interval(_claim(), PAPER, verdict) is verdict
    held = _hold_unprinted_interval(_claim(0.855, (0.715, 1.02)), PAPER, verdict)
    assert held["status"] == "unsupported" and verdict["status"] == "verified"   # not changed in place
