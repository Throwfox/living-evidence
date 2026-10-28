from living_evidence.tools.review.workload import (
    EXCLUDED_RESOLVED,
    HUMAN_REQUIRED,
    INFORMATIONAL_RESOLVED,
    NORMALIZATION_GOVERNANCE,
    REMEDIATION_REQUIRED,
    assessment_for_claim,
    classify_claim_review,
    classify_claims,
    workload_counts,
)
from living_evidence.tools.schema.models import (
    Claim,
    ClaimContentAssessment,
    ClaimRemediation,
    ClaimRelevance,
    Facet,
    Verification,
)


def _claim(claim_id="c_1", *, status="verified", cause="supported",
           relevance="protocol_specific", content="complete", reasons=None,
           estimate_id="ce_1"):
    return Claim(
        claim_id=claim_id,
        claim_family_id="cf_1",
        estimand_id="es_1",
        estimate_id=estimate_id,
        study_id="s_1",
        content_key=f"ck_{claim_id}",
        frame="PICO",
        population=Facet(label="adults"),
        intervention=Facet(label="GLP-1RA"),
        outcome=Facet(label="cancer"),
        needs_review=bool(reasons),
        review_reasons=list(reasons or []),
        extraction_check=Verification(status=status, cause=cause),
        relevance=ClaimRelevance(
            disposition=relevance, reason="test", method="test"),
        content_assessment=ClaimContentAssessment(
            evidence_type="quantitative" if content == "complete" else "incomplete",
            disposition=content, reasons=[] if content == "complete" else ["missing finding"]),
    )


def test_structured_statuses_define_the_operational_workload():
    assert classify_claim_review(_claim(reasons=["old extractor note"]))[
        "disposition"] == INFORMATIONAL_RESOLVED
    assert classify_claim_review(_claim(
        status="mismatch", cause="source_conflict", reasons=["finding"]))[
        "disposition"] == HUMAN_REQUIRED
    assert classify_claim_review(_claim(
        relevance="uncertain", reasons=["claim relevance: uncertain"]))[
        "disposition"] == HUMAN_REQUIRED
    assert classify_claim_review(_claim(
        status="unsupported", cause="source_not_found", reasons=["finding"]))[
        "disposition"] == REMEDIATION_REQUIRED
    assert classify_claim_review(_claim(
        relevance="out_of_scope", reasons=["claim_relevance"]))[
        "disposition"] == EXCLUDED_RESOLVED
    assert classify_claim_review(_claim(
        reasons=["normalize: outcome proposal requires semantic review"]))[
        "disposition"] == NORMALIZATION_GOVERNANCE


def test_human_decisions_take_precedence_over_internal_normalization():
    assessment = classify_claim_review(_claim(
        status="mismatch", cause="source_conflict",
        reasons=["finding", "normalize: outcome proposal requires semantic review"]))
    assert assessment["disposition"] == HUMAN_REQUIRED
    assert assessment["normalization_reason_count"] == 1


def test_v2_hierarchy_resolves_legacy_collision_when_estimates_are_unique():
    reason = "claim identity collision: same study/outcome/population/intervention/comparator (c_base)"
    claims = [
        _claim("c_base", reasons=[reason], estimate_id="ce_1"),
        _claim("c_variant", reasons=[reason], estimate_id="ce_2"),
    ]
    assessments = classify_claims(claims)
    assert {row["disposition"] for row in assessments.values()} == {
        INFORMATIONAL_RESOLVED}
    assert all("identity_collision_resolved_by_v2_hierarchy" in row["categories"]
               for row in assessments.values())


def test_duplicate_estimate_identity_keeps_collision_in_human_queue():
    reason = "claim identity collision: same study/outcome/population/intervention/comparator (c_base)"
    claims = [
        _claim("c_base", reasons=[reason], estimate_id="ce_same"),
        _claim("c_variant", reasons=[reason], estimate_id="ce_same"),
    ]
    assessments = classify_claims(claims)
    assert {row["disposition"] for row in assessments.values()} == {HUMAN_REQUIRED}


def test_active_collision_member_uses_complete_raw_group_for_resolution():
    reason = "claim identity collision: same study/outcome/population/intervention/comparator (c_base)"
    raw = [
        _claim("c_base", reasons=[reason], estimate_id="ce_1"),
        _claim("c_variant", reasons=[reason], estimate_id="ce_2"),
    ]
    assessments = classify_claims(
        [raw[0]], collision_reference_claims=raw)
    row = assessment_for_claim(assessments, raw[0])
    assert row["disposition"] == INFORMATIONAL_RESOLVED
    assert "identity_collision_resolved_by_v2_hierarchy" in row["categories"]


def test_estimate_review_key_takes_precedence_over_legacy_content_key():
    from living_evidence.tools.claims.hierarchy import attach_hierarchy
    claim = _claim(
        "c_human", status="mismatch", cause="source_conflict", reasons=["finding"])
    claim = attach_hierarchy(claim)
    estimate_key = claim.review_keys["estimate"]
    assessments = classify_claims(
        [claim], recorded_decisions={
            claim.content_key: {"verdict": "flag"},
            estimate_key: {"verdict": "approve"},
        })
    row = assessment_for_claim(assessments, claim)
    assert row["disposition"] == INFORMATIONAL_RESOLVED


def test_workload_counts_are_disjoint():
    assessments = classify_claims([
        _claim("c_info", reasons=["old note"]),
        _claim("c_human", status="mismatch", cause="model_error", reasons=["finding"]),
        _claim("c_internal", reasons=["normalize: population proposal requires semantic review"]),
    ])
    counts = workload_counts(assessments.values())
    assert counts[INFORMATIONAL_RESOLVED] == 1
    assert counts[HUMAN_REQUIRED] == 1
    assert counts[NORMALIZATION_GOVERNANCE] == 1


def test_raw_only_counts_reconcile_the_historical_review_population():
    assessments = classify_claims([
        _claim("c_clean", relevance="out_of_scope"),
        _claim("c_flagged", relevance="out_of_scope", reasons=["claim relevance"]),
    ])
    counts = workload_counts(assessments.values(), raw_only=True)
    assert counts[EXCLUDED_RESOLVED] == 1


def test_completed_human_decision_leaves_the_pending_queue():
    claim = _claim(
        "c_human", status="mismatch", cause="source_conflict", reasons=["finding"])
    assessments = classify_claims(
        [claim], recorded_decisions={
            "ck_c_human": {"verdict": "approve"},
        })
    assessment = assessment_for_claim(assessments, claim)
    assert assessment["disposition"] == INFORMATIONAL_RESOLVED
    assert assessment["recorded_human_decision"] is True


def test_duplicate_claim_ids_are_classified_as_distinct_instances():
    reason = "claim identity collision: same study/outcome/population/intervention/comparator (c_base)"
    claims = [
        _claim("c_base", reasons=[reason], estimate_id="ce_1"),
        _claim("c_base", reasons=[reason], estimate_id="ce_2"),
    ]
    assessments = classify_claims(claims)
    assert len(assessments) == 2
    assert all(assessment_for_claim(assessments, claim)["raw_flagged"]
               for claim in claims)


def test_terminal_pipeline_exclusion_leaves_active_remediation_queue():
    claim = _claim(
        status="unsupported", cause="source_not_found", reasons=["finding"])
    claim = claim.model_copy(update={
        "remediation": ClaimRemediation(
            disposition="excluded_unsupported", reason="bounded verification failed"),
    })
    assessment = classify_claim_review(claim)
    assert assessment["disposition"] == EXCLUDED_RESOLVED
    assert assessment["remediation_disposition"] == "excluded_unsupported"
