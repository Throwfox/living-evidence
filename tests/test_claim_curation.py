import json
from pathlib import Path

from living_evidence.tools.claims.curation import (
    active_claim_paths, build_claim_curation,
)
from living_evidence.tools.normalize.normalizer import FakeNormalizer
from living_evidence.tools.pipeline.normalize_run import run_normalize
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import (
    Claim, ClaimContentAssessment, ClaimRelevance, EstimateAttributes,
    EvidenceSpan, Facet, Finding, RWEMethods, Verification,
)


def _claim(cid: str, *, analysis_id: str = "primary", primary=True,
           relevance="protocol_specific", verification="verified") -> Claim:
    claim = Claim(
        claim_id=cid, study_id="s_1", frame="PICO",
        population=Facet(label="Adults"),
        intervention=Facet(label="GLP-1RA"),
        comparator=Facet(label="DPP-4i"),
        outcome=Facet(label="Cancer", is_primary=primary),
        estimate_attributes=EstimateAttributes(analysis_id=analysis_id),
        finding=Finding(effect="HR", value=0.8, ci=[0.7, 0.9], quote="HR 0.8"),
        evidence=[EvidenceSpan(
            field="finding", quote="HR 0.8", valid=True, chunk_id="ch_1",
            document_sha256="a" * 64)],
        relevance=ClaimRelevance(disposition=relevance, reason="test"),
        content_assessment=ClaimContentAssessment(
            evidence_type="quantitative", disposition="complete", reasons=[]),
        extraction_check=Verification(status=verification, cause="supported"),
        content_key=f"ck_{cid}",
    )
    return claim


def test_dry_run_preserves_raw_and_excludes_direct_prematch(tmp_path: Path):
    claims = tmp_path / "claims"
    claims.mkdir()
    write_node(_claim("c_keep"), claims / "c_keep.json")
    write_node(_claim("c_pre", analysis_id="primary_pre_psm"), claims / "c_pre.json")
    result = build_claim_curation(tmp_path)
    assert result["applied"] is False
    assert result["counts"]["curated_claims"] == 1
    assert result["counts"]["dispositions"]["excluded_pre_matching_estimate"] == 1
    assert not (tmp_path / "curated_claims").exists()
    assert len(list(claims.glob("c_*.json"))) == 2


def test_matched_analysis_with_historical_before_matching_count_is_retained(tmp_path: Path):
    claims = tmp_path / "claims"
    claims.mkdir()
    claim = _claim("c_matched", analysis_id="subgroup")
    claim = claim.model_copy(update={
        "estimate_attributes": claim.estimate_attributes.model_copy(update={
            "analysis_population": (
                "PS-matched patients (n=317 dual, n=1841 mono before matching)"),
        }),
    })
    write_node(claim, claims / "c_matched.json")
    result = build_claim_curation(tmp_path)
    assert result["counts"]["curated_claims"] == 1


def test_apply_writes_active_set_and_lineage_without_changing_raw(tmp_path: Path):
    claims = tmp_path / "claims"
    claims.mkdir()
    write_node(_claim("c_keep"), claims / "c_keep.json")
    write_node(_claim("c_scope", relevance="out_of_scope"), claims / "c_scope.json")
    result = build_claim_curation(tmp_path, apply=True, now="2026-10-26T12:00:00+00:00")
    assert result["counts"]["raw_claims"] == 2
    assert result["counts"]["curated_claims"] == 1
    assert [path.name for path in active_claim_paths(tmp_path)] == ["c_keep.json"]
    assert len(list(claims.glob("c_*.json"))) == 2
    assert (tmp_path / "claim-curation.json").is_file()
    assert list((tmp_path / "_audit" / "claim-curation").glob("*.json"))


def test_human_approval_promotes_mismatch_without_mutating_raw(tmp_path: Path):
    claims = tmp_path / "claims"
    claims.mkdir()
    mismatch = _claim("c_mismatch", verification="mismatch")
    mismatch.extraction_check = Verification(status="mismatch", cause="source_conflict")
    write_node(mismatch, claims / "c_mismatch.json")
    reviews = tmp_path / "reviews"
    reviews.mkdir()
    (reviews / f"{tmp_path.name}.json").write_text(json.dumps({
        "claims": {mismatch.content_key: {"verdict": "approve"}},
    }), encoding="utf-8")

    result = build_claim_curation(tmp_path, apply=True)
    assert result["counts"]["curated_claims"] == 1
    assert result["lineage"][0]["human_verdict"] == "approve"
    assert read_node(claims / "c_mismatch.json").extraction_check.status == "mismatch"


def test_exact_duplicate_merge_requires_identical_scientific_payload(tmp_path: Path):
    claims = tmp_path / "claims"
    claims.mkdir()
    write_node(_claim("c_a"), claims / "c_a.json")
    write_node(_claim("c_b"), claims / "c_b.json")
    distinct = _claim("c_c")
    distinct.finding = distinct.finding.model_copy(update={"value": 0.81})
    write_node(distinct, claims / "c_c.json")
    result = build_claim_curation(tmp_path)
    assert result["counts"]["curated_claims"] == 2
    assert result["counts"]["dispositions"]["merged_exact_duplicate"] == 1


def test_sensitivity_is_preserved_in_raw_and_excluded_from_default_curated_set(tmp_path: Path):
    claims = tmp_path / "claims"
    claims.mkdir()
    sensitivity = _claim("c_sensitivity", primary=False)
    sensitivity = sensitivity.model_copy(update={
        "outcome": sensitivity.outcome.model_copy(
            update={"label": "Sensitivity analysis: cancer"}),
        "rwe": RWEMethods(
            sensitivity_analyses=["Sensitivity analysis: cancer"]),
    })
    write_node(sensitivity, claims / "c_sensitivity.json")
    result = build_claim_curation(tmp_path)
    assert result["counts"]["curated_claims"] == 0
    assert result["counts"]["dispositions"]["excluded_analysis_role"] == 1
    assert (claims / "c_sensitivity.json").is_file()


def test_normalize_consumes_curated_set_and_keeps_raw_claims_immutable(tmp_path: Path):
    claims = tmp_path / "claims"
    claims.mkdir()
    write_node(_claim("c_keep"), claims / "c_keep.json")
    write_node(_claim("c_scope", relevance="out_of_scope"), claims / "c_scope.json")
    build_claim_curation(tmp_path, apply=True, now="2026-10-26T12:00:00+00:00")

    vocab = tmp_path / "vocab"
    vocab.mkdir()
    values = {
        "populations": [("adult", "Adults")],
        "interventions": [("glp1", "GLP-1RA")],
        "comparators": [("dpp4", "DPP-4i")],
        "outcomes": [("cancer", "Cancer")],
        "data_sources": [],
        "confounders": [],
    }
    for dimension, rows in values.items():
        payload = [{"code": code, "label": label, "status": "validated"}
                   for code, label in rows]
        (vocab / f"{dimension}.json").write_text(
            json.dumps(payload), encoding="utf-8")

    result = run_normalize(tmp_path, FakeNormalizer(), vocab_root=vocab)
    active = read_node(tmp_path / "curated_claims" / "c_keep.json")
    raw_keep = read_node(tmp_path / "claims" / "c_keep.json")
    raw_scope = read_node(tmp_path / "claims" / "c_scope.json")
    assert result["claims_coded"] == 1
    assert active.outcome.code == "cancer"
    assert raw_keep.outcome.code is None
    assert raw_scope.outcome.code is None
