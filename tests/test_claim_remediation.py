import hashlib

import pytest

from living_evidence.tools.claim_policy import assess_claim_content
from living_evidence.tools.extract.verifier import FakeVerifier
from living_evidence.tools.remediation.claims import (
    infer_effect_measure, run_claim_remediation, verification_evidence_changed,
)
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import (
    Claim, ClaimContentAssessment, ClaimRelevance, EvidenceSpan, Facet,
    Finding, Study, VenueType, Verification,
)


def _store(tmp_path):
    for name in ("claims", "studies", "fulltext"):
        (tmp_path / name).mkdir()
    study = Study(
        study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
        study_system="human", identifiers={"pmid": "1"})
    write_node(study, tmp_path / "studies" / "s_1.json")
    return tmp_path


def _claim(claim_id, *, finding, status="verified", cause="supported",
           prior_finding_valid=True):
    text = finding.quote or ""
    evidence = EvidenceSpan(
        field="finding", quote=text, chunk_id="ch_1",
        document_sha256=hashlib.sha256(text.encode()).hexdigest(),
        start_char=0, end_char=len(text), valid=True)
    claim = Claim(
        claim_id=claim_id, study_id="s_1", frame="PICO",
        population=Facet(label="adults"),
        intervention=Facet(label="GLP-1RA"),
        outcome=Facet(label="cancer"),
        finding=finding, evidence=[evidence],
        relevance=ClaimRelevance(disposition="protocol_specific", reason="test"),
        extraction_check=Verification(
            status=status, cause=cause,
            input_reference={"evidence": [{
                "field": "finding", "valid": prior_finding_valid,
            }]}),
    )
    content = assess_claim_content(claim)
    return claim.model_copy(update={
        "content_assessment": content,
        "needs_review": True,
        "review_reasons": [f"verify: {status}/{cause}"],
    })


def test_effect_measure_inference_handles_non_ratio_results():
    risk = _claim("c_rd", finding=Finding(
        value=4.1, ci=[0.4, 7.2], quote="risk difference 4.1 (0.4, 7.2)"))
    rate = _claim("c_rate", finding=Finding(
        value=1.33, quote="incidence rate 1.33 events per 10 000 person years"))
    assert infer_effect_measure(risk) == "RD"
    assert infer_effect_measure(rate) == "incidence rate"


def test_effect_measure_inference_does_not_treat_conjunction_or_as_odds_ratio():
    difference = _claim("c_diff", finding=Finding(
        value=-1.15,
        quote="Absolute risk difference (95% CI): -1.15 (-4.91, 2.48)"))
    absolute = _claim("c_abs", finding=Finding(
        value=-1.15,
        quote='risk of "death or cancer" per 100 users: -1.15'))
    odds = _claim("c_or", finding=Finding(
        value=.72, quote="OR 0.72 (95% CI 0.60 to 0.86)"))
    assert infer_effect_measure(difference) == "RD"
    assert infer_effect_measure(absolute) == "absolute risk"
    assert infer_effect_measure(odds) == "OR"


def test_anchor_repair_invalidates_prior_verification_input():
    claim = _claim(
        "c_stale", finding=Finding(effect="HR", value=.8, quote="HR 0.8"),
        status="unsupported", cause="source_not_found", prior_finding_valid=False)
    assert verification_evidence_changed(claim)


def test_runner_repairs_content_and_qualitative_status_and_finalizes_invalid(tmp_path):
    store = _store(tmp_path)
    claims = [
        _claim("c_rd", finding=Finding(
            value=4.1, ci=[0.4, 7.2], quote="risk difference 4.1 (0.4, 7.2)")),
        _claim("c_qual", finding=Finding(
            direction="lower", quote="directional trend toward lower risk"),
            status="unsupported", cause="qualitative_evidence"),
        _claim("c_bad", finding=Finding(
            quote="an analysis was conducted"), status="unsupported",
            cause="insufficient_claim_content"),
    ]
    for claim in claims:
        write_node(claim, store / "claims" / f"{claim.claim_id}.json")
    result = run_claim_remediation(store, finalize_unresolved=True)
    assert result["before"]["remediation_required"] == 3
    assert result["after"]["remediation_required"] == 0
    repaired = read_node(store / "claims" / "c_rd.json")
    qualitative = read_node(store / "claims" / "c_qual.json")
    invalid = read_node(store / "claims" / "c_bad.json")
    assert repaired.finding.effect == "RD"
    assert repaired.remediation.disposition == "repaired"
    assert qualitative.extraction_check.status == "verified"
    assert qualitative.remediation.disposition == "repaired"
    assert invalid.remediation.disposition == "excluded_invalid_claim"


def test_runner_reverifies_claim_after_anchor_repair(tmp_path):
    store = _store(tmp_path)
    text = "HR 0.8"
    (store / "fulltext" / "s_1.txt").write_text(text, encoding="utf-8")
    claim = _claim(
        "c_stale", finding=Finding(effect="HR", value=.8, quote=text),
        status="unsupported", cause="source_not_found", prior_finding_valid=False)
    # Legacy full text has a different document hash than this synthetic span;
    # FakeVerifier does not inspect context, allowing the runner contract itself
    # to be tested independently from source-window tests.
    write_node(claim, store / "claims" / "c_stale.json")
    result = run_claim_remediation(
        store, verifier=FakeVerifier({
            "status": "verified", "cause": "supported", "reason": "found",
        }))
    saved = read_node(store / "claims" / "c_stale.json")
    assert result["actions"]["reverified"] == 1
    assert saved.extraction_check.status == "verified"
    assert saved.remediation.disposition == "repaired"


def test_finalize_waits_for_required_reverification_when_verifier_is_absent(tmp_path):
    store = _store(tmp_path)
    claim = _claim(
        "c_stale", finding=Finding(effect="HR", value=.8, quote="HR 0.8"),
        status="unsupported", cause="source_not_found", prior_finding_valid=False)
    write_node(claim, store / "claims" / "c_stale.json")
    result = run_claim_remediation(store, finalize_unresolved=True)
    saved = read_node(store / "claims" / "c_stale.json")
    assert result["actions"]["awaiting_reverification"] == 1
    assert result["after"]["remediation_required"] == 1
    assert saved.remediation is None


def test_runner_checkpoints_each_claim_before_progress_callback(tmp_path):
    store = _store(tmp_path)
    for claim_id in ("c_1", "c_2"):
        write_node(_claim(
            claim_id, finding=Finding(quote="an analysis was conducted"),
            status="unsupported", cause="insufficient_claim_content",
        ), store / "claims" / f"{claim_id}.json")

    def interrupt_after_first(_event):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_claim_remediation(
            store, finalize_unresolved=True,
            on_progress=interrupt_after_first,
        )

    first = read_node(store / "claims" / "c_1.json")
    second = read_node(store / "claims" / "c_2.json")
    assert first.remediation.disposition == "excluded_invalid_claim"
    assert second.remediation is None
