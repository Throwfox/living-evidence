"""Deterministic, offline, end-to-end demonstration project.

The demo creates an isolated scientific store and advances it through the same
persisted artifacts consumed by every browser page.  All records are synthetic,
all stage outputs are local, and no network or model client is constructed.
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from living_evidence.tools.audit import write_artifact
from living_evidence.tools.canonical.rollup import build_canonical_questions
from living_evidence.tools.claim_policy import assess_claim_content
from living_evidence.tools.claims.hierarchy import (
    attach_hierarchy,
    build_hierarchy_nodes,
)
from living_evidence.tools.dashboard.build import build_dashboard
from living_evidence.tools.fidelity.run import run_fidelity
from living_evidence.tools.mismatch.cluster import build_clusters
from living_evidence.tools.mismatch.compute import build_distance_map
from living_evidence.tools.normalize.resilience import claims_fingerprint
from living_evidence.tools.schema.cli import checkpoint_after
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import (
    Claim,
    ClaimRelevance,
    EstimateAttributes,
    Estimand,
    EvidenceSpan,
    Facet,
    Finding,
    Provenance,
    Relevance,
    RWEMethods,
    Study,
    StudySystem,
    VenueType,
    Verification,
)
from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import (
    Picos,
    Protocol,
    new_state,
    record_aggregate,
    record_extract,
    record_fidelity,
    record_mismatch,
    record_normalize,
    record_run,
    set_protocol,
)

DEMO_VERSION = "full-pipeline-demo-v1"
DEMO_DESCRIPTION = (
    "Synthetic full-pipeline demonstration. All studies, claims, decisions, and "
    "results were generated locally for interface testing."
)


class _DemoFidelityJudge:
    """Return deterministic study-specific examples without an API call."""

    def judge(self, title: str, abstract: str, claims: list[dict]) -> dict:
        mapped = [row["claim_id"] for row in claims]
        if "Tirzepatide" in title:
            verdict = "overclaim"
            rationale = "The synthetic headline is stronger than its interval estimate."
        elif "Thyroid" in title:
            verdict = "caveat_omitted"
            rationale = "The synthetic headline omits the short follow-up caveat."
        else:
            verdict = "supported"
            rationale = "The synthetic headline agrees with the structured result."
        return {
            "fetched": "full-text",
            "headline_claims": [{
                "text": title,
                "verdict": verdict,
                "mapped_claim_ids": mapped,
                "rationale": rationale,
            }],
        }


def _study(study_id: str, title: str, year: int, pmid: str) -> Study:
    return Study(
        study_id=study_id,
        study_class="observational",
        study_design="cohort",
        study_system=StudySystem.human,
        venue_type=VenueType.peer_reviewed_journal,
        peer_review_status="peer-reviewed",
        identifiers={"pmid": pmid, "doi": f"10.0000/{study_id}"},
        title=title,
        year=year,
        lifecycle_status="extracted",
        verification=Verification(status="verified", cause="supported", backend="demo"),
        relevance=Relevance(
            relevant=True,
            confidence=1.0,
            reason="Synthetic record is inside the demo protocol.",
            judged_against="GLP-1 receptor agonists and cancer outcomes",
            screening_method="demo",
        ),
        provenance=Provenance(
            fetched="full-text",
            retrieved_at="2026-10-27T00:00:00+00:00",
            retrieval_query="synthetic full-pipeline demonstration",
            retrieval_sources=["local-demo"],
        ),
        body=(
            "Synthetic abstract and full-text surrogate for interface testing. "
            "This record does not describe a real publication."
        ),
        extraction_coverage={
            "coverage_status": "complete",
            "successful_chunks": 1,
            "total_chunks": 1,
            "failed_chunks": [],
        },
    )


def _claim(
    claim_id: str,
    study_id: str,
    *,
    intervention: tuple[str, str],
    outcome: tuple[str, str],
    value: float,
    ci: tuple[float, float],
    primary: bool,
    analysis_id: str,
    time_frame: str,
    subgroup: str | None = None,
) -> Claim:
    quote = f"The adjusted hazard ratio was {value:.2f} (95% CI {ci[0]:.2f} to {ci[1]:.2f})."
    base = Claim(
        claim_id=claim_id,
        study_id=study_id,
        frame="PICO+estimand",
        population=Facet(label="Adults with type 2 diabetes", code="t2d", confidence=1.0),
        intervention=Facet(label=intervention[0], code=intervention[1], confidence=1.0),
        comparator=Facet(label="Active comparator", code="active-comparator", confidence=1.0),
        outcome=Facet(
            label=outcome[0], code=outcome[1], confidence=1.0, is_primary=primary),
        estimand=Estimand(
            causal_contrast="ITT",
            comparator_strategy="active comparator",
            time_frame=time_frame,
            outcome_measure="incidence",
            analysis_population="propensity-score-matched cohort",
            population_summary_measure="hazard ratio",
        ),
        estimate_attributes=EstimateAttributes(
            analysis_id=analysis_id,
            arm_ids=[intervention[1], "active-comparator"],
            shared_control_id=f"{study_id}-active-comparator",
            comparison_direction="intervention_vs_comparator",
            analysis_population="propensity-score-matched cohort",
            estimator="Cox proportional hazards",
            time_frame=time_frame,
            outcome_measure="incidence",
        ),
        finding=Finding(
            effect="HR", value=value, ci=list(ci),
            direction="decrease" if value < 1 else "increase",
            quote=quote,
        ),
        rwe=RWEMethods(
            comparator_type="active_comparator",
            design_features=["new_user", "active_comparator"],
            confounding_adjustment_method="propensity score matching",
            analytic_method="Cox proportional hazards",
            subgroup_analyses=[subgroup] if subgroup else [],
        ),
        relevance=ClaimRelevance(
            disposition="protocol_specific",
            reason="Synthetic result matches the demo protocol.",
            judged_against="GLP-1 receptor agonists and cancer outcomes",
            method="human",
            human_adjudicated=True,
        ),
        extraction_check=Verification(
            status="verified", cause="supported", backend="demo", attempts=1),
        evidence=[EvidenceSpan(
            field="finding",
            quote=quote,
            chunk_id=f"{study_id}-chunk-1",
            section="Results",
            document_sha256=f"demo-{study_id}-document",
            start_char=0,
            end_char=len(quote),
            valid=True,
        )],
        provenance=Provenance(
            fetched="full-text",
            retrieved_at="2026-10-27T00:00:00+00:00",
            retrieval_sources=["local-demo"],
        ),
        content_key=f"demo-{claim_id}",
        code_status="validated",
    )
    return attach_hierarchy(base.model_copy(update={
        "content_assessment": assess_claim_content(base),
    }))


def _normalization_completion(store: Path, now: str, claims: list[Claim]) -> dict:
    applicable_fields = len(claims) * 4
    return {
        "schema_version": 1,
        "run_id": "demo-normalize-v1",
        "written_at": now,
        "claims_fingerprint": claims_fingerprint(store),
        "technical_completion": {
            "passed": True,
            "applicable_fields": applicable_fields,
            "completed_fields": applicable_fields,
            "incomplete_fields": 0,
            "persistence_failures": 0,
            "incomplete_by_disposition": {},
        },
        "synthesis_readiness": {
            "passed": True,
            "protocol_specific_claims": len(claims),
            "ready_claims": len(claims),
            "provisional_ready_claims": 0,
            "not_ready_claims": 0,
            "failures": [],
            "tier2_blocks_core_pico": False,
        },
        "completion_gate": {"passed": True, "reasons": []},
    }


def build_demo_store(store_dir: str | Path, *, project_name: str, now: str) -> dict:
    """Create one complete synthetic store. ``store_dir`` must be absent."""
    store = Path(store_dir)
    if store.exists():
        raise FileExistsError(f"demo target already exists: {store}")
    store.mkdir(parents=True)
    for name in ("studies", "claims", "_rejected", "claim_families", "estimands"):
        (store / name).mkdir()

    state = new_state(
        str(store), now=now,
        query="synthetic GLP-1 receptor agonist cancer outcomes demo",
        project_name=project_name,
    )
    state.demo_mode = True
    state.demo_description = DEMO_DESCRIPTION
    set_protocol(state, Protocol(
        research_question=(
            "Among adults with type 2 diabetes, how are GLP-1 receptor agonists "
            "associated with cancer incidence in synthetic observational evidence?"
        ),
        picos=Picos(
            population="Adults with type 2 diabetes",
            intervention="GLP-1 receptor agonists",
            comparator="Active glucose-lowering comparators",
            outcome="Cancer incidence",
            study_design="Observational cohort studies",
        ),
        inclusion=["Synthetic human observational demo records"],
        exclusion=["Real patient data", "Real publications"],
        scope_string="Synthetic GLP-1 and cancer evidence for interface demonstration.",
    ), now)
    save_state(state, store)

    studies = [
        _study("s_demo_001", "[DEMO] GLP-1 receptor agonists and colorectal cancer incidence", 2024, "90000001"),
        _study("s_demo_002", "[DEMO] Comparative GLP-1 therapy and colorectal cancer outcomes", 2025, "90000002"),
        _study("s_demo_003", "[DEMO] Tirzepatide and colorectal cancer risk", 2025, "90000003"),
        _study("s_demo_004", "[DEMO] Thyroid cancer incidence during GLP-1 therapy", 2026, "90000004"),
    ]
    for study in studies:
        write_node(study, store / "studies" / f"{study.study_id}.json")
    rejected = _study(
        "s_demo_rejected",
        "[DEMO] Randomized laboratory experiment outside the protocol",
        2026,
        "90000005",
    ).model_copy(update={
        "relevance": Relevance(
            relevant=False,
            confidence=1.0,
            reason="Synthetic interventional example is outside the demo protocol.",
            screening_method="demo",
        )
    })
    write_node(rejected, store / "_rejected" / f"{rejected.study_id}.json")

    find_result = {
        "total": 5, "trials": 0, "accepted": 4,
        "queued": 0, "rejected": 1, "flagged": 0,
    }
    state = load_state(store)
    record_run(state, find_result, now)
    save_state(state, store)
    checkpoint_after(
        state, store, "find",
        config={"mode": "offline_full_demo", "demo_version": DEMO_VERSION},
        counts=find_result, now=now)

    claims = [
        _claim(
            "c_demo_001", "s_demo_001",
            intervention=("GLP-1 receptor agonist", "glp1-ra"),
            outcome=("Colorectal cancer incidence", "colorectal-cancer-incidence"),
            value=0.78, ci=(0.67, 0.91), primary=True,
            analysis_id="primary-matched", time_frame="5 years"),
        _claim(
            "c_demo_002", "s_demo_002",
            intervention=("GLP-1 receptor agonist", "glp1-ra"),
            outcome=("Colorectal cancer incidence", "colorectal-cancer-incidence"),
            value=0.92, ci=(0.80, 1.06), primary=True,
            analysis_id="primary-matched", time_frame="5 years"),
        _claim(
            "c_demo_003", "s_demo_003",
            intervention=("Tirzepatide", "tirzepatide"),
            outcome=("Colorectal cancer incidence", "colorectal-cancer-incidence"),
            value=0.74, ci=(0.52, 1.05), primary=True,
            analysis_id="primary-matched", time_frame="5 years"),
        _claim(
            "c_demo_004", "s_demo_001",
            intervention=("GLP-1 receptor agonist", "glp1-ra"),
            outcome=("Thyroid cancer incidence", "thyroid-cancer-incidence"),
            value=1.08, ci=(0.84, 1.39), primary=False,
            analysis_id="secondary-matched", time_frame="3 years"),
        _claim(
            "c_demo_005", "s_demo_004",
            intervention=("GLP-1 receptor agonist", "glp1-ra"),
            outcome=("Thyroid cancer incidence", "thyroid-cancer-incidence"),
            value=1.31, ci=(1.02, 1.68), primary=True,
            analysis_id="primary-matched", time_frame="3 years"),
        _claim(
            "c_demo_006", "s_demo_002",
            intervention=("GLP-1 receptor agonist", "glp1-ra"),
            outcome=("Colorectal cancer incidence in adults with obesity", "colorectal-cancer-incidence"),
            value=0.71, ci=(0.55, 0.92), primary=False,
            analysis_id="subgroup-obesity", time_frame="5 years",
            subgroup="Adults with obesity"),
    ]
    by_study: dict[str, list[str]] = defaultdict(list)
    for claim in claims:
        write_node(claim, store / "claims" / f"{claim.claim_id}.json")
        by_study[claim.study_id].append(claim.claim_id)
    for study in studies:
        write_node(study.model_copy(update={"claims": by_study[study.study_id]}),
                   store / "studies" / f"{study.study_id}.json")
    families, estimands = build_hierarchy_nodes(claims)
    for family in families:
        write_node(family, store / "claim_families" / f"{family.claim_family_id}.json")
    for estimand in estimands:
        write_node(estimand, store / "estimands" / f"{estimand.estimand_id}.json")

    extract_result = {
        "studies_extracted": 4,
        "skipped": 0,
        "claims": len(claims),
        "flagged_claims": 0,
        "verify_mismatches": 0,
        "verifier_technical_failures": 0,
        "verification_attempted": len(claims),
        "verification_evaluable": len(claims),
        "claim_id_collision_claims": 0,
        "store_integrity_errors": 0,
        "needs_fulltext": [],
        "pmc_errors": [],
        "fulltext_errors": [],
        "fulltext_disposition_counts": {"identity_verified": 4},
    }
    state = load_state(store)
    record_extract(state, extract_result, now)
    save_state(state, store)
    checkpoint_after(
        state, store, "extract",
        config={"mode": "offline_full_demo", "demo_version": DEMO_VERSION},
        counts=extract_result, now=now)

    completion = _normalization_completion(store, now, claims)
    write_artifact(store / "normalization-completion.json", completion)
    normalize_result = {
        "claims_coded": len(claims),
        "fields_coded": len(claims) * 4,
        "fields_attempted": len(claims) * 4,
        "vocab_matched": len(claims) * 4,
        "normalizer_matched": 0,
        "normalizer_unreachable": 0,
        "pending_fields": 0,
        "persistence_failures": 0,
        "proposed_new": 0,
        "unmapped": 0,
        "needs_review": 0,
        "completion_gate_passed": True,
        "completion_gate_reasons": [],
    }
    state = load_state(store)
    record_normalize(state, normalize_result, now)
    save_state(state, store)
    checkpoint_after(
        state, store, "normalize",
        config={"mode": "offline_full_demo", "demo_version": DEMO_VERSION},
        counts=normalize_result, now=now)

    canonical = build_canonical_questions(store)
    state = load_state(store)
    record_aggregate(state, canonical, now)
    save_state(state, store)
    checkpoint_after(
        state, store, "canonicalize",
        config={"mode": "offline_full_demo", "demo_version": DEMO_VERSION},
        counts=canonical, now=now)

    distance = build_distance_map(store, formal_only=True)
    clusters = build_clusters(store, threshold=0.25)
    mismatch_map = {
        "pairs": distance["pairs"],
        "clusters": clusters["clusters"],
        "threshold": clusters["threshold"],
        "eligible_questions": clusters["eligible_questions"],
        "excluded_questions": clusters["excluded_questions"],
        "comparable_pairs": distance["comparable_pairs"],
        "incomparable_pairs": distance["incomparable_pairs"],
    }
    (store / "mismatch").mkdir(exist_ok=True)
    write_artifact(store / "mismatch" / "map.json", mismatch_map)
    mismatch_result = {
        "pairs": len(distance["pairs"]),
        "clusters": len(clusters["clusters"]),
        "conflicting_clusters": sum(
            row.get("agreement", {}).get("verdict") == "conflicting"
            for row in clusters["clusters"]),
        "eligible_questions": clusters["eligible_questions"],
        "excluded_questions": len(clusters["excluded_questions"]),
        "comparable_pairs": distance["comparable_pairs"],
        "incomparable_pairs": distance["incomparable_pairs"],
    }
    state = load_state(store)
    record_mismatch(state, mismatch_result, now)
    save_state(state, store)
    checkpoint_after(
        state, store, "mismatch",
        config={"mode": "offline_full_demo", "threshold": 0.25,
                "demo_version": DEMO_VERSION},
        counts=mismatch_result, now=now)

    fidelity_result = run_fidelity(store, _DemoFidelityJudge(), now=now)
    state = load_state(store)
    record_fidelity(state, fidelity_result, now)
    save_state(state, store)
    checkpoint_after(
        state, store, "fidelity",
        config={"judge": "offline-demo", "model": None, "demo_version": DEMO_VERSION},
        counts=fidelity_result, now=now)

    dashboard = build_dashboard(store)
    state = load_state(store)
    checkpoint_after(
        state, store, "dashboard",
        config={"mode": "offline_full_demo", "demo_version": DEMO_VERSION},
        counts=dashboard["counts"], now=now)

    write_artifact(store / "demo-manifest.json", {
        "demo": True,
        "demo_version": DEMO_VERSION,
        "created_at": now,
        "description": DEMO_DESCRIPTION,
        "external_requests": 0,
        "model_calls": 0,
        "synthetic_studies": len(studies),
        "synthetic_claims": len(claims),
        "dashboard": dashboard["counts"],
    })
    return {
        "store": str(store),
        "studies": len(studies),
        "claims": len(claims),
        "questions": canonical["questions"],
        "clusters": mismatch_result["clusters"],
        "dashboard": dashboard["path"],
        "external_requests": 0,
        "model_calls": 0,
    }
