"""Thin wrapper pages over the remaining pipeline stages: find, extract
(+ the manual-PDF-drop workflow), review, normalize, canonicalize, mismatch,
fidelity, dashboard. Each stage calls the same runner function + builds the
same LLM client objects `schema/cli.py` does from config.json, and records
a checkpoint afterward via the same `checkpoint_after` helper the CLI uses.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import RedirectResponse

from living_evidence.tools.review.workload import (
    EXCLUDED_RESOLVED,
    HUMAN_REQUIRED,
    INFORMATIONAL_RESOLVED,
    NORMALIZATION_GOVERNANCE,
    REMEDIATION_REQUIRED,
    assessment_for_claim,
    classify_claims,
    human_review_candidate_paths,
    load_recorded_decisions,
    workload_counts,
)
from living_evidence.tools.claims.curation import active_claim_paths
from living_evidence.tools.schema.cli import _build_normalizer, checkpoint_after
from living_evidence.tools.schema.mdio import read_node
from living_evidence.tools.sources.fulltext_identity import normalize_doi, normalize_pmid
from living_evidence.tools.state.io import load_state, save_state, state_path
from living_evidence.tools.state.materialized import effective_phase, materialized_facts
from living_evidence.tools.state.resume import imported_checkpoint_context
from living_evidence.webapp.versioning import version_rows as _version_rows
from living_evidence.tools.config import strip_placeholders
from living_evidence.webapp.budget import project_budget

router = APIRouter()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _store_dir(request: Request, slug: str) -> Path:
    store = request.app.state.stores_root / slug
    if not state_path(store).exists():
        raise HTTPException(404, f"no store named {slug!r}")
    return store


def _config(request: Request) -> dict:
    cfg_path = request.app.state.config_path
    if cfg_path.exists():
        return strip_placeholders(json.loads(cfg_path.read_text(encoding="utf-8")))
    return {}


def _load_demo_replay_stage(request: Request, store: Path, stage: str) -> dict | None:
    try:
        state = load_state(store)
    except (OSError, ValueError):
        return None
    if state.demo_kind != "checkpoint_replay":
        return None
    from living_evidence.tools.demo import advance_replay_store
    try:
        return advance_replay_store(
            store, stage, stores_root=request.app.state.stores_root, now=_now())
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


def _render(request: Request, slug: str, active: str, template: str, ctx: dict):
    state = load_state(_store_dir(request, slug))
    base_ctx = {"slug": slug, "project_name": state.project_name,
                "active": active, "current_path": str(request.url.path)}
    base_ctx.update(ctx)
    if ctx.get("version_rows"):
        from living_evidence.tools.state.checkpoint import reconcile_checkpoint_catalog
        reconcile_checkpoint_catalog(_store_dir(request, slug), state)
        base_ctx["version_rows"] = _versions(state, [(row["label"], row["phase"])
                                                    for row in ctx["version_rows"]])
    return request.app.state.templates.TemplateResponse(request, template, base_ctx)


def _versions(state, rows: list[tuple[str, str]]) -> list[dict]:
    return _version_rows(state, rows)


def _save_unique_upload(directory: Path, filename: str, raw: bytes) -> Path:
    """Sanitize and save an upload without a check-then-write race."""
    name = Path(filename).name
    candidate = directory / name
    counter = 1
    while True:
        try:
            with candidate.open("xb") as stream:
                stream.write(raw)
            return candidate
        except FileExistsError:
            candidate = directory / f"{Path(name).stem}-{counter}{Path(name).suffix}"
            counter += 1


def _store_revision(store: Path) -> tuple[int, ...]:
    """Cheap cache key for ledger and artifact changes made inside or outside the UI."""
    paths = (
        state_path(store), store / "claim-curation.json", store / "claims",
        store / "curated_claims", store / "studies", store / "_queue",
        store / "_rejected", store / "reviews", store / "canonical_question",
        store / "mismatch" / "map.json", store / "fidelity" / "map.json",
    )
    values = []
    for path in paths:
        try:
            values.append(path.stat().st_mtime_ns)
        except OSError:
            values.append(0)
    return tuple(values)


def _screening_reason_display(reason: str) -> tuple[str, str]:
    """Classify a stored screening flag for user-facing workflow semantics.

    Historical ``review_reasons`` intentionally retain every audit signal.  The
    screening workspace surfaces only unresolved decisions as pending work and
    renders completed adjudication or publication-status notes as green audit
    information.
    """
    normalized = reason.casefold()
    if "reviewer disagreement" in normalized and "tiebreak" in normalized:
        return "audit", "Initial reviewer disagreement resolved by tiebreaker"
    if "preprint" in normalized:
        return "audit", "Preprint · accepted under the current protocol"
    if "low confidence" in normalized:
        return "pending", reason
    if any(term in normalized for term in (
        "unjudged", "judge unreachable", "judge unavailable",
        "tiebreaker unreachable", "tiebreaker failed", "adjudication failed",
    )):
        return "pending", reason
    # Unknown legacy reasons remain visible as pending work until their workflow
    # meaning is explicitly mapped.
    return "pending", reason


@lru_cache(maxsize=48)
def _papers_cached(store_name: str, dirname: str,
                   revision: tuple[int, ...]) -> tuple[dict, ...]:
    """List every study under `<store>/<dirname>/` for display: id, title,
    abstract text (`body`), and verification note -- lets a human see with
    their own eyes whether what was found is an abstract or a full paper."""
    store = Path(store_name)
    out = []
    d = store / dirname
    if not d.is_dir():
        return tuple(out)
    for f in sorted(d.glob("*.json")):
        try:
            study = read_node(f)
        except (ValueError, OSError):
            continue
        identifiers = dict(study.identifiers or {})
        pmid = normalize_pmid(identifiers.get("pmid"))
        doi = normalize_doi(identifiers.get("doi"))
        reasons = list(study.review_reasons or [])
        downstream_terms = (
            "funding", "data sharing", "code availability", "conflict of interest",
            "protocol identifier", "registration", "full text", "extraction",
            "source identity", "supplement",
        )
        downstream_reasons = [
            reason for reason in reasons
            if any(term in reason.casefold() for term in downstream_terms)
        ]
        screening_reasons = [reason for reason in reasons if reason not in downstream_reasons]
        screening_pending_reasons: list[str] = []
        screening_audit_notes: list[str] = []
        for reason in screening_reasons:
            category, label = _screening_reason_display(reason)
            if category == "pending":
                screening_pending_reasons.append(label)
            else:
                screening_audit_notes.append(label)
        if downstream_reasons:
            screening_audit_notes.append(
                "Screening complete · downstream metadata or extraction note recorded"
            )
        out.append({
            "study_id": study.study_id, "title": study.title or "(untitled)",
            "body": study.body or "(no abstract text captured)",
            "identifiers": identifiers, "pmid": pmid, "doi": doi,
            "pubmed_url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else None,
            "doi_url": f"https://doi.org/{quote(doi, safe='/')}" if doi else None,
            "verification_note": study.verification.note if study.verification else None,
            "needs_review": study.needs_review, "review_reasons": reasons,
            # Compatibility alias: this now contains only unresolved screening
            # work.  Resolved and downstream notes retain their own audit fields.
            "screening_review_reasons": screening_pending_reasons,
            "screening_pending_reasons": screening_pending_reasons,
            "screening_audit_notes": screening_audit_notes,
            "downstream_review_reasons": downstream_reasons,
            "screening_input": study.screening_input,
            "screening_input_sha256": study.screening_input_sha256,
        })
    return tuple(out)


def _papers(store: Path, dirname: str) -> list[dict]:
    return list(_papers_cached(str(store.resolve()), dirname, _store_revision(store)))


@lru_cache(maxsize=24)
def _claim_inventory_cached(store_name: str,
                            revision: tuple[int, ...]) -> tuple[tuple, int]:
    store = Path(store_name)
    claims = []
    read_errors = 0
    for path in active_claim_paths(store):
        try:
            claims.append(read_node(path))
        except (OSError, ValueError):
            read_errors += 1
    return tuple(claims), read_errors


def _claim_inventory(store: Path) -> tuple[list, int]:
    claims, read_errors = _claim_inventory_cached(
        str(store.resolve()), _store_revision(store))
    return list(claims), read_errors


def _human_review_candidate_inventory(store: Path) -> tuple[list, int]:
    claims = []
    read_errors = 0
    for path in human_review_candidate_paths(store):
        try:
            claims.append(read_node(path))
        except (OSError, ValueError):
            read_errors += 1
    return claims, read_errors


def _study_metadata(store: Path) -> dict[str, dict]:
    return {paper["study_id"]: paper for paper in _papers(store, "studies")}


def _page(items: list, page: int, page_size: int, *, path: str,
          query: dict[str, str | list[str]]) -> dict:
    page_size = min(max(page_size, 10), 100)
    pages = max(1, (len(items) + page_size - 1) // page_size)
    page = min(max(page, 1), pages)
    start = (page - 1) * page_size

    def page_url(target: int) -> str:
        return f"{path}?{urlencode({**query, 'page': target, 'page_size': page_size}, doseq=True)}"

    return {
        "items": items[start:start + page_size], "page": page, "pages": pages,
        "total": len(items), "page_size": page_size,
        "previous_url": page_url(page - 1) if page > 1 else None,
        "next_url": page_url(page + 1) if page < pages else None,
    }


def _extract_inventory(store: Path, *, q: str, status: str, page: int,
                       page_size: int, slug: str) -> dict:
    studies = _papers(store, "studies")
    claims, read_errors = _claim_inventory(store)
    candidates, candidate_read_errors = _human_review_candidate_inventory(store)
    decisions = load_recorded_decisions(store, slug)
    assessments = classify_claims(
        claims, recorded_decisions=decisions,
        collision_reference_claims=candidates)
    workload = workload_counts(assessments.values(), raw_only=True)
    candidate_assessments = classify_claims(
        candidates, recorded_decisions=decisions,
        collision_reference_claims=candidates)
    claims_by_study: dict[str, list] = {}
    review_counts: dict[str, int] = {}
    for claim in candidates:
        if assessment_for_claim(candidate_assessments, claim)["human_review_required"]:
            review_counts[claim.study_id] = review_counts.get(claim.study_id, 0) + 1
    for claim in claims:
        claims_by_study.setdefault(claim.study_id, []).append(claim)
    rows = []
    for study in studies:
        study_claims = claims_by_study.get(study["study_id"], [])
        count = len(study_claims)
        claim_views = []
        for claim in study_claims:
            assessment = assessment_for_claim(assessments, claim)
            claim_views.append({
                "claim_id": claim.claim_id,
                "population": _facet_view(claim.population),
                "intervention": _facet_view(claim.intervention),
                "comparator": _facet_view(claim.comparator),
                "outcome": _facet_view(claim.outcome),
                "details": _claim_display_details(claim),
                "human_review_required": assessment["human_review_required"],
                "review_categories": assessment["categories"],
                "review_reasons": list(claim.review_reasons or []),
            })
        rows.append({
            "study_id": study["study_id"], "title": study["title"],
            "pmid": study.get("pmid"), "doi": study.get("doi"),
            "pubmed_url": study.get("pubmed_url"), "doi_url": study.get("doi_url"),
            "claim_count": count, "review_count": review_counts.get(study["study_id"], 0),
            "status": "with_claims" if count else "without_claims",
            "claims": claim_views,
        })
    q_norm = q.strip().casefold()
    if q_norm:
        rows = [row for row in rows if q_norm in " ".join([
            row["title"], row["study_id"], row["pmid"] or "", row["doi"] or "",
        ]).casefold()]
    if status in {"with_claims", "without_claims"}:
        rows = [row for row in rows if row["status"] == status]
    elif status == "human_review":
        rows = [row for row in rows if row["review_count"]]
    rows.sort(key=lambda row: (-row["claim_count"], row["title"].casefold()))
    return {
        "summary": {
            "studies": len(studies), "studies_with_claims": len(claims_by_study),
            "studies_without_claims": max(0, len(studies) - len(claims_by_study)),
            "claims": len(claims), "claims_needing_review": sum(review_counts.values()),
            "claims_needing_remediation": workload[REMEDIATION_REQUIRED],
            "normalization_governance": workload[NORMALIZATION_GOVERNANCE],
            "read_errors": read_errors + candidate_read_errors,
        },
        "q": q, "status_filter": status,
        "page_data": _page(rows, page, page_size, path=f"/store/{slug}/extract",
                           query={"q": q, "status": status}),
    }


def _fidelity_inventory(store: Path) -> dict:
    path = store / "fidelity" / "map.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"available": False, "studies": [], "counts": {}}
    studies = list(payload.get("studies") or [])
    counts = dict(payload.get("counts") or {})
    if not counts:
        for row in studies:
            verdict = row.get("verdict") or "unjudged"
            counts[verdict] = counts.get(verdict, 0) + 1
    return {"available": True, "studies": studies, "counts": counts}


def _facet_view(facet) -> dict[str, str | None]:
    if facet is None:
        return {"label": "—", "code": None}
    codes = [facet.code, *(facet.code_list or [])]
    return {"label": facet.label or "—", "code": ", ".join(dict.fromkeys(c for c in codes if c)) or None}


def _first_text(*values) -> str | None:
    for value in values:
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


def _number(value) -> str | None:
    return f"{value:,}" if isinstance(value, int) else None


def _group_value(label: str | None, count: int | None) -> str:
    if label and count is not None:
        return f"{label} (n={count:,})"
    return label or (_number(count) if count is not None else "—")


def _claim_display_details(claim) -> dict[str, str]:
    """Prepare source-grounded Claim fields for the normalization browser."""
    rwe = claim.rwe
    counts = rwe.counts if rwe else None
    n_exposed = counts.n_exposed if counts else None
    n_comparator = counts.n_comparator if counts else None
    n_events = counts.n_events if counts else None
    cohort_size = (n_exposed + n_comparator
                   if n_exposed is not None and n_comparator is not None else None)

    estimate = claim.estimate_attributes
    estimand = claim.estimand
    analysis_population = _first_text(
        estimate.analysis_population if estimate else None,
        estimand.analysis_population if estimand else None,
    )
    matching_context = " ".join(filter(None, [
        analysis_population,
        rwe.confounding_adjustment_method if rwe else None,
        " ".join(rwe.design_features) if rwe else None,
    ])).casefold()
    is_matched = "match" in matching_context

    follow_up_window = None
    if rwe and (rwe.follow_up_start or rwe.follow_up_exit):
        follow_up_window = " → ".join(filter(None, [rwe.follow_up_start, rwe.follow_up_exit]))
    follow_up_time = _first_text(
        estimate.time_frame if estimate else None,
        estimand.time_frame if estimand else None,
    )

    finding = claim.finding
    effect_parts: list[str] = []
    if finding:
        if finding.effect:
            effect_parts.append(finding.effect)
        if finding.value is not None:
            effect_parts.append(f"{finding.value:g}")
        if finding.ci and len(finding.ci) >= 2:
            effect_parts.append(f"95% CI {finding.ci[0]:g}–{finding.ci[1]:g}")
        if finding.direction:
            effect_parts.append(finding.direction)
    effect_result = " · ".join(effect_parts)
    if finding and finding.quote:
        effect_result = (f"{effect_result} — {finding.quote}"
                         if effect_result else finding.quote)

    valid_spans = [span for span in claim.evidence if span.valid]
    valid_evidence = valid_spans[0] if valid_spans else None
    source_anchor = "—"
    if valid_evidence:
        location = [
            valid_evidence.field.replace("_", " ").title(),
            valid_evidence.section,
            valid_evidence.chunk_id,
        ]
        if valid_evidence.start_char is not None and valid_evidence.end_char is not None:
            location.append(f"characters {valid_evidence.start_char:,}–{valid_evidence.end_char:,}")
        location.append(f"{len(valid_spans)} validated anchor{'s' if len(valid_spans) != 1 else ''}")
        source_anchor = " · ".join(value for value in location if value)

    event_rate = "—"
    if n_events is not None:
        event_rate = f"{n_events:,} events recorded; structured rate pending"

    return {
        "cohort_size": _number(cohort_size) or "—",
        "case_group": _group_value(claim.intervention.label, n_exposed),
        "control_group": _group_value(
            claim.comparator.label if claim.comparator else None, n_comparator),
        "matched_analysis_cohort_size": (_number(cohort_size) or "—") if is_matched else "—",
        "matched_glp1ra_users": (_number(n_exposed) or "—") if is_matched else "—",
        "matched_non_users": (_number(n_comparator) or "—") if is_matched else "—",
        "analysis_population": analysis_population or "—",
        "follow_up_window": follow_up_window or "—",
        "follow_up_time": follow_up_time or "—",
        "confounding_control_method": (
            rwe.confounding_adjustment_method if rwe and rwe.confounding_adjustment_method else "—"),
        "effect_results": effect_result or "—",
        "event_rate": event_rate,
        "source_anchor": source_anchor,
    }


def _normalize_inventory(store: Path, state, *, q: str, status: str, page: int,
                         page_size: int, slug: str,
                         roles: list[str] | None = None,
                         role_filter: bool = False) -> dict:
    from living_evidence.tools.claims.role import ROLES, claim_role

    selected_roles = list(dict.fromkeys(roles or []))
    unknown_roles = [role for role in selected_roles if role not in ROLES]
    if unknown_roles:
        raise HTTPException(422, f"unknown claim role: {', '.join(unknown_roles)}")
    if not role_filter:
        selected_roles = list(ROLES)

    claims, read_errors = _claim_inventory(store)
    candidates, candidate_read_errors = _human_review_candidate_inventory(store)
    decisions = load_recorded_decisions(store, slug)
    assessments = classify_claims(
        claims, recorded_decisions=decisions,
        collision_reference_claims=candidates)
    workload = workload_counts(assessments.values(), raw_only=True)
    candidate_assessments = classify_claims(
        candidates, recorded_decisions=decisions,
        collision_reference_claims=candidates)
    candidate_workload = workload_counts(candidate_assessments.values(), raw_only=True)
    studies = _study_metadata(store)
    rows = []
    for claim in claims:
        assessment = assessment_for_claim(assessments, claim)
        study = studies.get(claim.study_id, {})
        facets = {
            "population": _facet_view(claim.population),
            "intervention": _facet_view(claim.intervention),
            "comparator": _facet_view(claim.comparator),
            "outcome": _facet_view(claim.outcome),
        }
        coded = sum(1 for facet in facets.values() if facet["code"])
        proposal_count = len(claim.proposal_refs)
        details = _claim_display_details(claim)
        rows.append({
            "claim_id": claim.claim_id, "study_id": claim.study_id,
            "study_title": study.get("title", claim.study_id),
            "pmid": study.get("pmid"), "doi": study.get("doi"),
            "pubmed_url": study.get("pubmed_url"), "doi_url": study.get("doi_url"),
            "facets": facets, "coded_facets": coded,
            "details": details,
            "claim_role": claim_role(claim),
            "code_status": claim.code_status or "unclassified",
            "proposal_count": proposal_count,
            "needs_review": assessment["human_review_required"],
            "review_disposition": assessment["disposition"],
            "review_categories": assessment["categories"],
            "review_reasons": claim.review_reasons,
        })
    q_norm = q.strip().casefold()
    if q_norm:
        rows = [row for row in rows if q_norm in " ".join([
            row["claim_id"], row["study_id"], row["study_title"],
            row["pmid"] or "", row["doi"] or "",
            row["pubmed_url"] or "", row["doi_url"] or "",
            *(facet["label"] for facet in row["facets"].values()),
            *(facet["code"] or "" for facet in row["facets"].values()),
        ]).casefold()]
    if status == "has_code":
        rows = [row for row in rows if row["coded_facets"] > 0]
    elif status == "coded":
        rows = [row for row in rows if row["coded_facets"] == 4]
    elif status == "missing":
        rows = [row for row in rows if row["coded_facets"] < 4]
    elif status == "proposed":
        rows = [row for row in rows if row["proposal_count"]]
    elif status == "review":
        rows = [row for row in rows if row["needs_review"]]
    elif status == "remediation":
        rows = [row for row in rows if row["review_disposition"] == REMEDIATION_REQUIRED]
    elif status == "governance":
        rows = [row for row in rows if row["review_disposition"] == NORMALIZATION_GOVERNANCE]
    elif status == "resolved":
        rows = [row for row in rows if row["review_disposition"] in {
            EXCLUDED_RESOLVED, INFORMATIONAL_RESOLVED}]

    # Facet counts reflect the current text/status result set before the role
    # selection, so each checkbox shows how many claims it contributes.
    role_counts = {role: sum(row["claim_role"] == role for row in rows)
                   for role in ROLES}
    if role_filter:
        rows = [row for row in rows if row["claim_role"] in selected_roles]

    # Imported checkpoint counts describe the checkpoint's own phase.  A final
    # Fidelity checkpoint therefore carries Fidelity counts and must not hide
    # the earlier Normalize metrics retained in the ledger.  Merge per field,
    # giving the Normalize phase authoritative precedence.
    imported = imported_checkpoint_context(state)
    counts = dict(imported.get("counts") or {}) if imported else {}
    phase = state.phases.get("normalize")
    if phase and phase.counts:
        counts.update(phase.counts)
    from living_evidence.tools.normalize.resilience import split_completion_gate_reasons
    recorded_gate_reasons = list(counts.get("completion_gate_reasons") or [])
    blocking_gate_reasons, vocabulary_advisories = split_completion_gate_reasons(
        recorded_gate_reasons)
    effective_gate_passed = bool(counts.get("completion_gate_passed")) or bool(
        recorded_gate_reasons and not blocking_gate_reasons)
    return {
        "summary": {
            "claims": len(claims), "claims_coded": counts.get("claims_coded"),
            "fields_coded": counts.get("fields_coded"),
            "fields_attempted": counts.get("fields_attempted"),
            "matched": counts.get("matched"), "proposed_new": counts.get("proposed_new"),
            "missing": counts.get("missing"),
            "raw_needs_review": counts.get("needs_review"),
            "human_review_required": candidate_workload[HUMAN_REQUIRED],
            "remediation_required": workload[REMEDIATION_REQUIRED],
            "normalization_governance": workload[NORMALIZATION_GOVERNANCE],
            "excluded_resolved": workload[EXCLUDED_RESOLVED],
            "informational_resolved": workload[INFORMATIONAL_RESOLVED],
            "technical_complete": counts.get("technical_complete"),
            "completion_gate_passed": effective_gate_passed,
            "completion_gate_reasons": blocking_gate_reasons,
            "vocabulary_advisories": vocabulary_advisories,
            "read_errors": read_errors + candidate_read_errors,
        },
        "q": q, "status_filter": status,
        "role_filter": role_filter,
        "selected_roles": selected_roles,
        "role_options": [
            {"value": role, "label": role.title(), "count": role_counts[role]}
            for role in ROLES
        ],
        "page_data": _page(rows, page, page_size, path=f"/store/{slug}/normalize",
                           query={"q": q, "status": status,
                                  "role_filter": "1" if role_filter else "0",
                                  "roles": selected_roles if role_filter else []}),
    }


def _review_workload_inventory(store: Path) -> dict:
    candidates, candidate_read_errors = _human_review_candidate_inventory(store)
    active_claims, active_read_errors = _claim_inventory(store)
    decisions = load_recorded_decisions(store, store.name)
    candidate_assessments = classify_claims(
        candidates, recorded_decisions=decisions,
        collision_reference_claims=candidates)
    active_assessments = classify_claims(
        active_claims, recorded_decisions=decisions,
        collision_reference_claims=candidates)
    candidate_counts = workload_counts(candidate_assessments.values(), raw_only=True)
    active_counts = workload_counts(active_assessments.values(), raw_only=True)
    raw_flagged = sum(
        1 for assessment in candidate_assessments.values()
        if assessment["raw_flagged"])
    return {
        "review_summary": {
            "claims": len(active_claims),
            "human_candidate_claims": len(candidates),
            "human_candidate_layer": "raw_claims",
            "pipeline_layer": "curated_claims",
            "raw_flagged": raw_flagged,
            "human_review_required": candidate_counts[HUMAN_REQUIRED],
            "remediation_required": active_counts[REMEDIATION_REQUIRED],
            "normalization_governance": active_counts[NORMALIZATION_GOVERNANCE],
            "excluded_resolved": active_counts[EXCLUDED_RESOLVED],
            "informational_resolved": active_counts[INFORMATIONAL_RESOLVED],
            "read_errors": candidate_read_errors + active_read_errors,
        }
    }


# ---- find -----------------------------------------------------------------

FIND_DESCRIPTION = ("Searches PubMed + ClinicalTrials.gov for your query, screens every result "
                    "against your protocol with an AI relevance judge, and citation-gates each "
                    "one. Only title + abstract are looked at here -- full text is fetched later, "
                    "during Extract, and only for studies that end up accepted.")

OFFLINE_DEMO_RESULT = {
    "total": 4,
    "trials": 1,
    "accepted": 2,
    "queued": 1,
    "rejected": 1,
    "flagged": 1,
}

OFFLINE_DEMO_STUDIES = {
    "accepted": [
        {
            "study_id": "DEMO-ACC-001",
            "title": "[DEMO] GLP-1 receptor agonists and cancer outcomes in adults",
            "body": "[Synthetic abstract for local UI testing. This is not a real paper.] "
                    "A mock cohort study description used to preview the accepted-study layout.",
            "verification_note": None,
            "needs_review": True,
            "review_reasons": ["demo screening flag"],
            "screening_input": None,
            "screening_input_sha256": None,
        },
        {
            "study_id": "DEMO-ACC-002",
            "title": "[DEMO] Comparative safety of glucose-lowering therapies",
            "body": "[Synthetic abstract for local UI testing. This is not a real paper.] "
                    "A second mock study used to preview the accepted-study layout.",
            "verification_note": None,
            "needs_review": False,
            "review_reasons": [],
            "screening_input": None,
            "screening_input_sha256": None,
        },
    ],
    "queued": [
        {
            "study_id": "DEMO-QUEUE-001",
            "title": "[DEMO] Unverified citation example for the queue",
            "body": "[Synthetic abstract for local UI testing. This is not a real paper.] "
                    "This sample previews the citation decision queue.",
            "verification_note": "Demo only: sample citation intentionally awaits a decision.",
            "needs_review": False,
            "review_reasons": [],
            "screening_input": {
                "protocol": "Synthetic demo protocol",
                "search_scope": "Local preview only",
                "title": "[DEMO] Unverified citation example for the queue",
                "abstract": "[Synthetic abstract; not a real paper.]",
            },
            "screening_input_sha256": "demo-only",
        },
    ],
    "rejected": [
        {
            "study_id": "DEMO-REJ-001",
            "title": "[DEMO] Out-of-scope study example",
            "body": "[Synthetic abstract for local UI testing. This is not a real paper.] "
                    "This sample previews the read-only rejected-study layout.",
            "verification_note": None,
            "needs_review": False,
            "review_reasons": [],
            "screening_input": None,
            "screening_input_sha256": None,
        },
    ],
}


def _replay_find_inputs(store: Path, state) -> dict:
    expected = {"query": state.query or "", "retmax": 25, "focus": ""}
    try:
        manifest = json.loads((store / "demo-manifest.json").read_text(encoding="utf-8"))
        expected.update((manifest.get("recorded_inputs") or {}).get("find") or {})
    except (OSError, json.JSONDecodeError):
        pass
    if str(expected.get("query") or "").startswith("paired-regression-"):
        from living_evidence.tools.demo import recover_replay_query

        roots = [store]
        if state.demo_replay_source:
            roots.append(Path(state.demo_replay_source))
        for root in roots:
            recovered, cohort_id = recover_replay_query(
                root, str(expected.get("query") or ""))
            if cohort_id and recovered != cohort_id:
                expected["input_cohort_id"] = cohort_id
                expected["query"] = recovered
            if not str(expected.get("query") or "").startswith("paired-regression-"):
                break
    return expected


def _replay_stage_inputs(store: Path, stage: str) -> dict:
    """Return the frozen controls recorded for one replay stage."""
    try:
        manifest = json.loads((store / "demo-manifest.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return dict((manifest.get("recorded_inputs") or {}).get(stage) or {})


def _as_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().casefold() in {"1", "true", "yes", "on"}


def _canonical_roles(value: str | None) -> frozenset[str]:
    roles = {item.strip().casefold() for item in str(value or "").split(",")
             if item.strip()}
    if not roles or "all" in roles:
        return frozenset({"primary", "secondary", "subgroup", "sensitivity"})
    return frozenset(roles)


def _replay_configuration_warning(stage_label: str, mismatches: list[str]) -> str:
    return (
        f"The saved {stage_label} result used different "
        + ", ".join(mismatches)
        + ". Restore the recorded values shown on this page, then run the stage again."
    )


def _find_context(request: Request, store: Path, state, default_query: str, result, warning=None,
                  *, retmax: int | None = None, focus: str | None = None):
    accepted = _papers(store, "studies")
    # Imported historical stores can carry a run/cohort identifier in state.query.
    # Resolve the preserved executable query for every project so the Find page
    # presents the scientific input that produced the stored screening results.
    expected = _replay_find_inputs(store, state)
    facts = materialized_facts(store)
    return {"phase": effective_phase(state, store, "find", facts),
            "default_query": default_query, "result": result,
            "description": FIND_DESCRIPTION, "warning": warning,
            "find_retmax": retmax if retmax is not None else expected.get("retmax", 25),
            "find_focus": focus if focus is not None else expected.get("focus", ""),
            "demo_expected_inputs": expected,
            "input_cohort_id": expected.get("input_cohort_id"),
            "version_rows": _versions(state, [("Find (this stage)", "find")]),
            "accepted": accepted,
            "accepted_review_count": sum(bool(row["screening_pending_reasons"])
                                         for row in accepted),
            "accepted_audit_count": sum(bool(row["screening_audit_notes"])
                                        for row in accepted),
            "queued": _papers(store, "_queue"),
            "rejected": _papers(store, "_rejected")}


@router.get("/store/{slug}/find")
def find_page(request: Request, slug: str, warning: str | None = None):
    store = _store_dir(request, slug)
    state = load_state(store)
    display_inputs = _replay_find_inputs(store, state)
    from living_evidence.tools.schema.steps import is_cohort_label
    default_query = (display_inputs.get("query") or state.query
                     or (state.protocol.scope_string if state.protocol else ""))
    if is_cohort_label(default_query):
        default_query = ""
    return _render(request, slug, "find", "stages/find.html",
                   _find_context(request, store, state, default_query, None, warning,
                                 retmax=display_inputs.get("retmax"),
                                 focus=display_inputs.get("focus")))


@router.post("/store/{slug}/find")
def find_run(request: Request, slug: str, query: str = Form(...), retmax: int = Form(25),
             focus: str = Form(""), mode: str = Form("live")):
    store = _store_dir(request, slug)
    state = load_state(store)
    if state.demo_kind == "checkpoint_replay":
        expected = _replay_find_inputs(store, state)
        mismatches = []
        if query.strip() != str(expected.get("query") or "").strip():
            mismatches.append("search query")
        if retmax != int(expected.get("retmax") or 25):
            mismatches.append("maximum results")
        if focus != str(expected.get("focus") or ""):
            mismatches.append("study-design focus")
        if mismatches:
            warning = (
                "This replay result was recorded with a different "
                + ", ".join(mismatches)
                + ". Restore the recorded values shown below, then run the stage again."
            )
            return _render(request, slug, "find", "stages/find.html",
                           _find_context(request, store, state, query, None, warning,
                                         retmax=retmax, focus=focus))
    replay = _load_demo_replay_stage(request, store, "find")
    if replay is not None:
        state = load_state(store)
        ctx = _find_context(request, store, state, query, replay)
        ctx["next_stage"] = {
            "message": "Saved search and screening results are loaded. Continue to Extract.",
            "links": [("Extract", f"/store/{slug}/extract")],
        }
        return _render(request, slug, "find", "stages/find.html", ctx)
    if mode == "offline_demo":
        state = load_state(store)
        ctx = _find_context(request, store, state, query, OFFLINE_DEMO_RESULT)
        ctx.update(OFFLINE_DEMO_STUDIES)
        ctx["offline_demo"] = True
        return _render(request, slug, "find", "stages/find.html", ctx)
    if mode != "live":
        raise HTTPException(400, f"unsupported find mode {mode!r}")

    from living_evidence.tools.sources import pubmed, clinicaltrials
    from living_evidence.tools.digest.gate import (
        GateUnreachable, SubprocessGate, preflight_gate, resolve_gate)
    from living_evidence.tools.pipeline import find_digest as _find_digest
    from living_evidence.tools.find.relevance import ScreeningProtocol
    from living_evidence.tools.sources.design import resolve_excluded_tiers, resolve_focus_name
    from living_evidence.tools.state.ledger import record_run

    cfg = _config(request)
    # Same rule as the CLI: no search and no paid screening unless the gate can start.
    gate_setup = resolve_gate(cfg, request.app.state.config_path)
    try:
        preflight_gate(gate_setup)
    except GateUnreachable as exc:
        raise HTTPException(
            400, f"citation gate cannot start: {exc}. Nothing was searched or screened.")

    state = load_state(store)
    scope = None
    if state.protocol is not None:
        p = state.protocol
        scope = ScreeningProtocol(
            research_question=p.research_question, population=p.picos.population,
            intervention=p.picos.intervention, comparator=p.picos.comparator,
            outcome=p.picos.outcome, study_design=p.picos.study_design,
            inclusion=list(p.inclusion), exclusion=list(p.exclusion), scope_string=p.scope_string)

    ds = cfg.get("design_screen", {})
    explicit = set(ds["excluded_tiers"]) if "excluded_tiers" in ds else None
    focus = focus or ds.get("focus")
    excluded_tiers = resolve_excluded_tiers(focus, explicit)
    fetch_trials = resolve_focus_name(focus, explicit) != "rwd"

    api_key = cfg.get("ncbi_api_key")
    retrieval_audit = {}
    records = pubmed.search_pubmed(query, retmax=retmax, api_key=api_key,
                                   audit=retrieval_audit)
    trials = (clinicaltrials.search_clinicaltrials(query, page_size=retmax) if fetch_trials else [])
    gate = SubprocessGate(gate_setup.cmd, env=gate_setup.env)

    judge = None
    or_key = cfg.get("openrouter_api_key")
    if or_key:
        from living_evidence.agent.dual_reviewer_judge import DualReviewerRelevanceJudge
        rj = cfg.get("relevance_judge", {})
        judge = DualReviewerRelevanceJudge(
            api_key=or_key, reviewer_a_model=rj.get("reviewer_a_model", "anthropic/claude-haiku-4.5"),
            reviewer_b_model=rj.get("reviewer_b_model", "google/gemini-3-flash-preview"),
            tiebreaker_model=rj.get("tiebreaker_model", "anthropic/claude-sonnet-4.6"),
            tiebreaker_enabled=rj.get("tiebreaker_enabled", True))

    rf = cfg.get("review_flag", {})
    try:
        with project_budget(store, cfg, "find", state=state):
            result = _find_digest.run_find_digest(records, trials, gate=gate, store_dir=str(store), judge=judge,
                                                  query=query, scope=scope, excluded_tiers=excluded_tiers,
                                                  review_min_confidence=rf.get("min_confidence",
                                                                               _find_digest.DEFAULT_REVIEW_MIN_CONFIDENCE),
                                                  retrieval_audit=retrieval_audit)
    except GateUnreachable as exc:
        # Raised by the test lookup made before any screening call.
        raise HTTPException(
            400, f"citation gate cannot verify: {exc}. Nothing was screened.")
    record_run(state, result, now=_now())
    save_state(state, store)
    checkpoint_after(state, store, "find",
                     config={"retmax": retmax, "focus": focus,
                             "relevance_judge": cfg.get("relevance_judge") if or_key else None},
                     counts=result, now=_now())
    ctx = _find_context(request, store, state, query, result)
    if result.get("queued", 0):
        ctx["next_stage"] = {
            "message": (f"{result['queued']} paper(s) are queued below with an unverifiable "
                        "citation -- accept or reject them before moving on, or move on now and "
                        "come back later."),
            "links": [("Go to Extract anyway", f"/store/{slug}/extract")]}
    else:
        ctx["next_stage"] = {"message": "Find is done. Move on to pull claims out of what was accepted.",
                             "links": [("Go to Extract", f"/store/{slug}/extract")]}
    return _render(request, slug, "find", "stages/find.html", ctx)


@router.post("/store/{slug}/find/queue/accept")
def find_queue_accept(request: Request, slug: str, study_id: str = Form(...)):
    from living_evidence.tools.pipeline.queue_review import accept_queued_study
    store = _store_dir(request, slug)
    try:
        accept_queued_study(store, study_id, now=_now())
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return RedirectResponse(f"/store/{slug}/find", status_code=303)


@router.post("/store/{slug}/find/queue/reject")
def find_queue_reject(request: Request, slug: str, study_id: str = Form(...)):
    from living_evidence.tools.pipeline.queue_review import reject_queued_study
    store = _store_dir(request, slug)
    try:
        reject_queued_study(store, study_id, now=_now())
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return RedirectResponse(f"/store/{slug}/find", status_code=303)


# ---- extract (+ manual PDF drop-in workflow) -------------------------------

EXTRACT_DESCRIPTION = ("Reads every accepted study and pulls out its individual findings as "
                      "structured claims, using two LLM extractors reconciled by a judge, then "
                      "verifies each claim against the source text.")


_SOURCE_DISPOSITION_LABELS = {
    "tdm_only": "TDM-only source",
    "transient_error": "Temporary retrieval failure",
    "access_denied": "Automated access denied",
    "not_found": "No available source found",
    "identity_mismatch": "Source belongs to a different study",
    "identity_ambiguous": "Source identity needs review",
    "invalid_fulltext": "Source has no usable full text",
    "license_unknown": "Source license needs review",
    "not_open_access": "No open-access copy found",
    "closed_access": "No open-access copy found",
    "license_ambiguous": "Source license needs review",
    "oa_landing_only": "Repository page found; no usable document",
    "doi_oa_not_configured": "Unpaywall contact email not configured",
    "invalid_source_url": "Source link is invalid",
    "not_checked": "No saved source check",
    "source_file_missing": "Previously recorded source file is missing",
    "index_unreadable": "Saved source index could not be read",
    "upload_unusable": "Uploaded file changed, or does not match this study",
}

_FULLTEXT_SOURCE_LABELS = {
    "pmc": "PubMed Central", "pmc_cloud": "PubMed Central",
    "doi_oa": "Open-access PDF (by DOI)", "openalex_oa": "Open-access PDF (OpenAlex)",
    "local": "File in the project",
}


def _fulltext_inventory(store: Path, *, receipt_override: dict | None = None) -> dict:
    """Summarize saved source checks without fetching documents.

    Studies with full text are told apart: found by the automatic search, or
    uploaded. An uploaded file is matched to its study when it is filed, with no
    saved check of its own, so it counts when extraction can read it."""
    from living_evidence.tools.pipeline.extract_run import local_fulltext
    from living_evidence.tools.schema.mdio import read_node
    fulltext_dir = store / "fulltext"
    warnings = []

    def read_object(name):
        path = fulltext_dir / name
        if not path.exists():
            return {}
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(value, dict):
                raise ValueError("expected an object")
            return value
        except (OSError, ValueError):
            warnings.append(f"Saved full-text {name} could not be read. Run Find full text to refresh it.")
            return {}

    index = read_object("index.json")
    index_unreadable = bool(warnings)

    def receipt_records(receipt):
        records = {r["study_id"]: r for r in receipt.get("fulltext_resolutions", [])
                   if isinstance(r, dict) and r.get("study_id")}
        # Older receipts may contain only unresolved-study summaries.
        for r in [*receipt.get("needs_fulltext", []), *receipt.get("fulltext_errors", [])]:
            if isinstance(r, dict) and r.get("study_id"):
                records.setdefault(r["study_id"], {**r, "extraction_allowed": False})
        return records

    def checked_time(record):
        try:
            value = datetime.fromisoformat(record["checked_at"].replace("Z", "+00:00"))
            return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
        except (KeyError, TypeError, ValueError, AttributeError):
            return None

    # Acquisition receipts describe one run, which may cover only a subset.
    # The durable status map also includes later checks during extraction.
    has_status = (fulltext_dir / "status.json").exists()
    if has_status:
        saved_status = read_object("status.json")
        saved_records = saved_status.get("studies") or {}
        records = {sid: record for sid, record in saved_records.items()
                   if isinstance(record, dict)} if isinstance(saved_records, dict) else {}
        receipt = receipt_override or {}
        for sid, record in receipt_records(receipt).items():
            current = records.get(sid)
            incoming_time, current_time = checked_time(record), checked_time(current or {})
            if current is None or (incoming_time is not None and
                                   (current_time is None or incoming_time > current_time)):
                records[sid] = record
    else:
        receipt = receipt_override if receipt_override is not None else read_object("acquisition.json")
        records = receipt_records(receipt)
    pending = 0
    missing, automatic, uploaded = [], [], []
    studies = _papers(store, "studies")
    root = fulltext_dir.resolve()

    def source_exists(raw_path):
        if not isinstance(raw_path, str) or not raw_path:
            return False
        try:
            candidate = (fulltext_dir / raw_path).resolve()
            return candidate.is_relative_to(root) and candidate.is_file()
        except (OSError, RuntimeError):
            return False

    def disposition_label(value):
        return _SOURCE_DISPOSITION_LABELS.get(value, value.replace("_", " ").capitalize())

    for study in studies:
        sid = study["study_id"]
        record = records.get(sid, {})
        entry = index.get(sid) if isinstance(index.get(sid), dict) else {}
        identity = entry.get("identity") if isinstance(entry.get("identity"), dict) else {}
        indexed_available = (source_exists(entry.get("active_path"))
                             and identity.get("extraction_allowed") is True)
        recorded_available = (record.get("extraction_allowed") is True
                              and source_exists(record.get("source_path")))
        checked_unavailable = record.get("extraction_allowed") is False
        is_upload = entry.get("source") == "manual_pdf_ingest"
        if is_upload:
            usable = not index_unreadable and local_fulltext(
                fulltext_dir, sid, study=read_node(store / "studies" / f"{sid}.json")) is not None
        else:
            usable = not index_unreadable and not checked_unavailable and (
                indexed_available or recorded_available)
        if usable:
            waiting = bool(entry.get("extraction_pending", record.get("requires_reextract")))
            pending += waiting
            by_hand = is_upload or record.get("disposition") == "local_user_attested"
            source = entry.get("source") or record.get("source") or "local"
            (uploaded if by_hand else automatic).append({
                **study, "pending": waiting, "filename": entry.get("source_filename"),
                "source_label": _FULLTEXT_SOURCE_LABELS.get(source, source.replace("_", " "))})
            continue
        observed = {value for value in record.get("observed_dispositions", []) if isinstance(value, str)}
        sources = record.get("source_dispositions") or {}
        if not isinstance(sources, dict):
            sources = {}
        source_outcomes = []
        for source, values in sorted(sources.items()):
            if isinstance(values, list):
                values = [v for v in values if isinstance(v, str)]
                observed.update(values)
                source_outcomes.append({"source": source.replace("_", " "),
                                        "outcomes": "; ".join(disposition_label(v) for v in values)})
        if isinstance(record.get("disposition"), str):
            observed.add(record["disposition"])
        if index_unreadable:
            observed.add("index_unreadable")
        elif is_upload:
            observed = {"upload_unusable" if source_exists(entry.get("active_path"))
                        else "source_file_missing"}
        elif record.get("extraction_allowed") is True or entry:
            if not source_exists(entry.get("active_path") or record.get("source_path")):
                observed.add("source_file_missing")
            elif not observed:
                observed.add("identity_ambiguous")
        if not observed:
            observed.add("not_checked")
        checked_at = checked_time(record)
        missing.append({**study, "reasons": [disposition_label(v) for v in sorted(observed)],
                        "source_outcomes": source_outcomes,
                        "checked_at": (checked_at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
                                       if checked_at else None)})
    return {"studies": len(studies), "available": len(automatic) + len(uploaded),
            "automatic_studies": automatic, "uploaded_studies": uploaded,
            "missing": len(missing), "pending_extraction": pending,
            "missing_studies": missing, "warnings": warnings,
            "run_id": receipt.get("run_id"),
            "checked_studies": len(receipt_records(receipt)),
            "has_saved_status": has_status,
            "selected_studies_only": receipt.get("selected_study_ids") is not None}


def _extract_context(store: Path, state, slug: str, *, q: str = "", status: str = "all",
                     page: int = 1, page_size: int = 25, **extra) -> dict:
    from living_evidence.tools.review.generate import ensure_review_html_current

    try:
        review_path = ensure_review_html_current(store, slug=slug, human_only=True)
    except (OSError, ValueError) as exc:
        review_path = None
        if not extra.get("warning"):
            extra["warning"] = f"Review workspace refresh failed: {exc}"
    facts = materialized_facts(store)
    return {
        "phase": effective_phase(state, store, "extract", facts),
        "demo_kind": state.demo_kind,
        "imported_results": bool(imported_checkpoint_context(state)),
        "review_phase": state.phases.get("review"),
        "fidelity_phase": state.phases.get("fidelity"),
        "review_html": review_path.name if review_path else None,
        "description": EXTRACT_DESCRIPTION,
        "fidelity_description": FIDELITY_DESCRIPTION,
        "fidelity": _fidelity_inventory(store),
        "fulltext": _fulltext_inventory(
            store, receipt_override=extra.get("acquisition_result") or extra.get("result")),
        "replay_fidelity_ready": (
            state.demo_kind != "checkpoint_replay"
            or state.demo_replay_stage in {
                "extract", "fidelity", "normalize", "canonicalize", "mismatch", "dashboard"
            }
        ),
        **_review_workload_inventory(store),
        **_extract_inventory(
            store, q=q, status=status, page=page, page_size=page_size, slug=slug),
        "version_rows": _versions(state, [
            ("Extract", "extract"), ("Human review", "review"),
            ("Abstract check", "fidelity"), ("Find (upstream)", "find")]),
        **extra,
    }


@router.get("/store/{slug}/extract")
def extract_page(request: Request, slug: str, warning: str | None = None,
                 q: str = "", status: str = "all", page: int = 1, page_size: int = 25):
    store = _store_dir(request, slug)
    state = load_state(store)
    return _render(request, slug, "extract", "stages/extract.html",
                   _extract_context(store, state, slug, q=q, status=status, page=page,
                                    page_size=page_size, result=None, warning=warning))


def _run_extract(request: Request, store: Path):
    from living_evidence.tools.pipeline.extract_run import run_extract
    from living_evidence.tools.sources import doi_oa, pmc_cloud, pubmed
    from living_evidence.tools.state.ledger import record_extract

    cfg = _config(request)
    or_key = cfg.get("openrouter_api_key")
    if not or_key:
        raise HTTPException(400, "openrouter_api_key not set; extraction needs an LLM backend")
    api_key = cfg.get("ncbi_api_key")

    state = load_state(store)
    scope = state.protocol.scope_string if state.protocol else None

    from living_evidence.agent.dual_verifier import DualVerifier
    from living_evidence.tools.schema.steps import build_extractor, extraction_models
    ex = cfg.get("extract", {})
    models, verify_enabled = extraction_models(cfg)
    extractor = build_extractor(cfg, or_key, models)
    verifier = None if not verify_enabled else DualVerifier(
        api_key=or_key, verifier_a_model=models["verifier_a"],
        verifier_b_model=models["verifier_b"], judge_model=models["verify_judge"])

    with project_budget(store, cfg, "extract", state=state):
        result = run_extract(str(store), extractor, scope=scope, fetch=pubmed._default_fetch,
                             api_key=api_key, verifier=verifier,
                             openalex_fetch=doi_oa._default_fetch,
                             pmc_cloud_fetch=pmc_cloud._default_fetch,
                             unpaywall_email=cfg.get("unpaywall_email"),
                             numeric_claims_only=ex.get("numeric_claims_only") is True)
    record_extract(state, result, now=_now())
    save_state(state, store)
    checkpoint_after(state, store, "extract",
                     config={"extractor_a_model": models["extractor_a"],
                             "extractor_b_model": models["extractor_b"],
                             "judge_model": models["judge"],
                             "chunking": ex.get("chunking", {}),
                             "verify_enabled": verify_enabled},
                     counts=result, now=_now())
    return state, result


@router.post("/store/{slug}/extract/acquire")
def extract_acquire(request: Request, slug: str):
    from living_evidence.tools.pipeline.extract_run import run_acquire_fulltext
    from living_evidence.tools.sources import doi_oa, pmc_cloud, pubmed
    from living_evidence.tools.state.ledger import record_fulltext_acquisition

    store = _store_dir(request, slug)
    state = load_state(store)
    if state.demo_kind == "checkpoint_replay":
        raise HTTPException(409, "The replay demo uses saved sources. Open a research project to find full text.")
    cfg = _config(request)
    result = run_acquire_fulltext(
        store, fetch=pubmed._default_fetch, api_key=cfg.get("ncbi_api_key"),
        openalex_fetch=doi_oa._default_fetch, pmc_cloud_fetch=pmc_cloud._default_fetch,
        unpaywall_email=cfg.get("unpaywall_email"))
    record_fulltext_acquisition(state, result, now=_now())
    save_state(state, store)
    return _render(request, slug, "extract", "stages/extract.html",
                   _extract_context(store, state, slug, acquisition_result=result))


def _extract_next_stage(slug: str, result: dict) -> dict:
    if result.get("fulltext_errors"):
        return {"message": (f"{len(result['fulltext_errors'])} full-text acquisitions failed "
                            "transiently or technically; retry Extract before treating this "
                            "stage as complete."),
                "links": [("Review available claims", f"/store/{slug}/extract#review")]}
    if result.get("needs_fulltext"):
        return {"message": (f"{len(result['needs_fulltext'])} studies still need a usable source. "
                            "Review source outcomes, retry Find full text, or upload an available copy. "
                            "The abstract check has run on the available extracted evidence."),
                "links": [("Review available claims", f"/store/{slug}/extract#review"),
                         ("View abstract check results", f"/store/{slug}/extract#fidelity")]}
    return {"message": "Extraction and its automatic abstract check are complete. Resolve any scientific-review items, then continue to Normalize.",
           "links": [("Review claims", f"/store/{slug}/extract#review"),
                     ("View abstract check results", f"/store/{slug}/extract#fidelity"),
                     ("Normalize", f"/store/{slug}/normalize")]}


def _run_fidelity_after_extract(request: Request, store: Path) -> tuple[object, dict | None, str | None]:
    """Run the extraction quality check while preserving a completed Extract run.

    Fidelity has its own phase and checkpoint.  A transient fidelity failure is
    therefore retryable from the Fidelity tab without discarding extraction.
    """
    try:
        state, result = _run_fidelity(request, store)
        return state, result, None
    except Exception as exc:  # the configured remote judge can raise backend-specific errors
        return load_state(store), None, (
            "Extraction completed. The automatic abstract check needs a retry: "
            f"{type(exc).__name__}: {exc}"
        )


@router.post("/store/{slug}/extract")
def extract_run(request: Request, slug: str):
    store = _store_dir(request, slug)
    replay = _load_demo_replay_stage(request, store, "extract")
    if replay is not None:
        fidelity_replay = _load_demo_replay_stage(request, store, "fidelity")
        state = load_state(store)
        return _render(request, slug, "extract", "stages/extract.html", _extract_context(
            store, state, slug, result=replay, fidelity_result=fidelity_replay,
            next_stage={"message": "Saved extraction and abstract check results are loaded. Continue to Normalize.",
                        "links": [("View abstract check results", f"/store/{slug}/extract#fidelity"),
                                  ("Normalize", f"/store/{slug}/normalize")]},
        ))
    state, result = _run_extract(request, store)
    state, fidelity_result, fidelity_warning = _run_fidelity_after_extract(
        request, store)
    return _render(request, slug, "extract", "stages/extract.html",
                   _extract_context(store, state, slug, result=result,
                                    fidelity_result=fidelity_result,
                                    warning=fidelity_warning,
                                    next_stage=_extract_next_stage(slug, result)))


@router.post("/store/{slug}/extract/ingest")
async def extract_ingest_and_rerun(request: Request, slug: str, files: list[UploadFile]):
    from living_evidence.tools.ingest.run import run_ingest

    store = _store_dir(request, slug)
    dest = store / "fulltext" / "ingest"
    dest.mkdir(parents=True, exist_ok=True)
    for f in files:
        if f.filename:
            _save_unique_upload(dest, f.filename, await f.read())

    ingest_result = run_ingest(str(store))
    state = load_state(store)
    save_state(state, store)
    checkpoint_after(state, store, "ingest",
                     config={"dry_run": False},
                     counts={k: len(v) for k, v in ingest_result.items() if isinstance(v, list)},
                     now=_now())

    state, extract_result = _run_extract(request, store)
    state, fidelity_result, fidelity_warning = _run_fidelity_after_extract(
        request, store)
    return _render(request, slug, "extract", "stages/extract.html",
                   _extract_context(
                       store, state, slug, result=extract_result,
                       fidelity_result=fidelity_result,
                       warning=fidelity_warning,
                       ingest_result=ingest_result,
                       next_stage=_extract_next_stage(slug, extract_result)))


# ---- review -----------------------------------------------------------------

REVIEW_DESCRIPTION = ("Resolve the claims that require a scientific judgment. Technical-repair "
                     "and vocabulary-review items remain in their respective workflows.")


@router.get("/store/{slug}/review")
def review_page(request: Request, slug: str, warning: str | None = None):
    suffix = "?status=human_review#review"
    if warning:
        suffix = f"?status=human_review&warning={quote(warning)}#review"
    return RedirectResponse(f"/store/{slug}/extract{suffix}", status_code=303)


@router.post("/store/{slug}/review/generate")
def review_generate(request: Request, slug: str):
    from living_evidence.tools.review.generate import generate_review_html
    store = _store_dir(request, slug)
    try:
        generate_review_html(str(store), slug=slug, human_only=True)
    except (OSError, ValueError) as exc:
        state = load_state(store)
        return _render(request, slug, "extract", "stages/extract.html",
                       _extract_context(
                           store, state, slug, result=None,
                           warning=f"Review workspace generation failed: {exc}"))
    return RedirectResponse(f"/store/{slug}/extract?status=human_review#review", status_code=303)


@router.post("/store/{slug}/review/import")
async def review_import(request: Request, slug: str, file: UploadFile):
    from living_evidence.tools.claims.curation import build_claim_curation
    from living_evidence.tools.review.reviews_io import import_reviews, reviews_path
    from living_evidence.tools.review.overlay import Overlay
    from living_evidence.tools.review.workload import decision_key_for_claim
    from living_evidence.tools.schema.mdio import read_node
    from living_evidence.tools.state.ledger import record_review

    store = _store_dir(request, slug)
    tmp = store / f".reviews-upload-{slug}.json"
    tmp.write_bytes(await file.read())
    try:
        counts = import_reviews(str(store), str(tmp), slug=slug)
    finally:
        tmp.unlink(missing_ok=True)

    present = set()
    for cf in human_review_candidate_paths(store):
        claim = read_node(cf)
        present.add(decision_key_for_claim(claim))
        present.add(claim.content_key)
    present.discard(None)
    ov = Overlay.load(reviews_path(store, slug))
    rollup = ov.rollup(present)

    curation = build_claim_curation(
        store, apply=True, review_slug=slug, now=_now())
    rollup["active_claims"] = curation["counts"]["curated_claims"]
    rollup["human_reviewed_claims"] = counts.get("claims", 0)

    state = load_state(store)
    record_review(state, rollup, now=_now())
    save_state(state, store)
    checkpoint_after(state, store, "reviews-import", config={"file": file.filename}, counts=rollup, now=_now())

    return RedirectResponse(
        f"/store/{slug}/extract?status=human_review#imported-review", status_code=303)


# ---- normalize / canonicalize / mismatch / fidelity / dashboard -----------

NORMALIZE_DESCRIPTION = ("Maps each claim's facets (population/intervention/comparator/outcome) to "
                        "canonical vocabulary codes, so claims that used different wording for the "
                        "same concept can be compared like-for-like.")


@router.get("/store/{slug}/normalize")
def normalize_page(request: Request, slug: str, warning: str | None = None,
                   q: str = "", status: str = "all", page: int = 1, page_size: int = 25,
                   roles: list[str] | None = Query(None), role_filter: bool = False):
    store = _store_dir(request, slug)
    state = load_state(store)
    inventory = _normalize_inventory(
        store, state, q=q, status=status, page=page, page_size=page_size, slug=slug,
        roles=roles, role_filter=role_filter)
    return _render(request, slug, "normalize", "stages/normalize.html",
                   {"phase": state.phases.get("normalize"), "result": None, "warning": warning,
                    "description": NORMALIZE_DESCRIPTION,
                    "normalize_bioportal": _as_bool(
                        _replay_stage_inputs(store, "normalize").get("bioportal_first"))
                        if state.demo_kind == "checkpoint_replay" else False,
                    "demo_expected_inputs": _replay_stage_inputs(store, "normalize"),
                    **inventory,
                    "version_rows": _versions(state, [("Normalize (this stage)", "normalize"),
                                                       ("Extract (upstream)", "extract")])})


def _run_normalize(request: Request, store: Path, bioportal: bool = False):
    from living_evidence.tools.pipeline.normalize_run import run_normalize
    from living_evidence.tools.state.ledger import record_normalize

    from living_evidence.tools.schema.cli import _llm_backend_key, _LLM_BACKEND_KEY_FIELD

    cfg = _config(request)
    if bioportal:
        cfg.setdefault("normalize", {})["bioportal_first"] = True
    backend, api_key = _llm_backend_key(cfg)
    if not api_key:
        key_field = _LLM_BACKEND_KEY_FIELD.get(backend, "openrouter_api_key")
        raise HTTPException(400, f"{key_field} not set; normalization needs an LLM backend")
    normalizer = _build_normalizer(cfg, api_key)
    with project_budget(store, cfg, "normalize"):
        result = run_normalize(str(store), normalizer, run_config=cfg.get("normalize", {}))

    state = load_state(store)
    record_normalize(state, result, now=_now())
    save_state(state, store)
    nz = cfg.get("normalize", {})
    checkpoint_after(state, store, "normalize",
                     config={"dual": bool(nz.get("dual")), "model": nz.get("model"),
                             "a_model": nz.get("a_model"), "b_model": nz.get("b_model"),
                             "bioportal_first": bool(nz.get("bioportal_first")),
                             "llm_backend": backend, "resilience": nz.get("resilience", {})},
                     counts=result, now=_now())
    return state, result


@router.post("/store/{slug}/normalize")
def normalize_run(request: Request, slug: str, bioportal: bool = Form(False)):
    store = _store_dir(request, slug)
    state = load_state(store)
    expected = (_replay_stage_inputs(store, "normalize")
                if state.demo_kind == "checkpoint_replay" else {})
    if "bioportal_first" in expected and bioportal != _as_bool(expected["bioportal_first"]):
        inventory = _normalize_inventory(
            store, state, q="", status="all", page=1, page_size=25, slug=slug)
        return _render(request, slug, "normalize", "stages/normalize.html", {
            "phase": state.phases.get("normalize"), "result": None,
            "warning": _replay_configuration_warning(
                "normalization", ["BioPortal setting"]),
            "description": NORMALIZE_DESCRIPTION, **inventory,
            "normalize_bioportal": bioportal,
            "demo_expected_inputs": expected,
            "version_rows": _versions(state, [("Normalize (this stage)", "normalize"),
                                                ("Extract (upstream)", "extract")]),
        })
    replay = _load_demo_replay_stage(request, store, "normalize")
    if replay is not None:
        state = load_state(store)
        inventory = _normalize_inventory(
            store, state, q="", status="all", page=1, page_size=25, slug=slug)
        return _render(request, slug, "normalize", "stages/normalize.html", {
            "phase": state.phases.get("normalize"), "result": replay,
            "description": NORMALIZE_DESCRIPTION, **inventory,
            "normalize_bioportal": bioportal, "demo_expected_inputs": expected,
            "version_rows": _versions(state, [("Normalize (this stage)", "normalize"),
                                                ("Extract (upstream)", "extract")]),
            "next_stage": {"message": "Saved normalization results are loaded. Continue to Canonicalize.",
                           "links": [("Canonicalize", f"/store/{slug}/canonicalize")]},
        })
    state, result = _run_normalize(request, store, bioportal=bioportal)
    inventory = _normalize_inventory(
        store, state, q="", status="all", page=1, page_size=25, slug=slug)
    return _render(request, slug, "normalize", "stages/normalize.html",
                   {"phase": state.phases.get("normalize"), "result": result,
                    "description": NORMALIZE_DESCRIPTION,
                    "normalize_bioportal": bioportal, "demo_expected_inputs": {},
                    **inventory,
                    "version_rows": _versions(state, [("Normalize (this stage)", "normalize"),
                                                       ("Extract (upstream)", "extract")]),
                    "next_stage": ({"message": "Normalize passed the completion gate. Move on to Canonicalize.",
                                    "links": [("Canonicalize", f"/store/{slug}/canonicalize")]}
                                   if result.get("completion_gate_passed") else
                                   {"message": "Normalize is incomplete. Review the result and resume Normalize; Canonicalize is blocked.",
                                    "links": [("Run Normalize again", f"/store/{slug}/normalize")]})})


# ---- vocabulary governance -------------------------------------------------

def _vocabulary_draft_path(store: Path) -> Path:
    return store / "_audit" / "vocabulary-review" / "draft-decisions.json"


def _load_vocabulary_drafts(store: Path) -> dict:
    try:
        payload = json.loads(_vocabulary_draft_path(store).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return dict(payload.get("decisions") or {})


def _vocabulary_inventory(store: Path, *, q: str = "", dimension: str = "all",
                          decision: str = "all", page: int = 1,
                          page_size: int = 50, slug: str = "") -> dict:
    from living_evidence.tools.normalize.governance import (
        load_proposal_records, vocabulary_identity,
    )
    from living_evidence.tools.normalize.vocab import VOCAB_ROOT
    from living_evidence.tools.normalize.vocab_review_triage import triage_records

    references: dict[str, int] = {}
    claim_references: dict[str, set[str]] = {}
    affected_claims: set[str] = set()
    derived_details: dict[str, dict[str, Counter]] = {}
    from living_evidence.tools.normalize.reconcile_existing_vocab import _field_data
    for path in active_claim_paths(store):
        try:
            claim = read_node(path)
        except (OSError, ValueError):
            continue
        claim_payload = claim.model_dump(mode="json")
        proposal_ids = set(claim.proposal_refs.values())
        if proposal_ids:
            affected_claims.add(claim.claim_id)
        for field_path, proposal_id in claim.proposal_refs.items():
            references[proposal_id] = references.get(proposal_id, 0) + 1
            detail = derived_details.setdefault(proposal_id, {
                "dimensions": Counter(), "labels": Counter(),
                "codes": Counter(), "field_paths": Counter(),
            })
            derived_dimension, derived_code, derived_label = _field_data(
                claim_payload, field_path)
            detail["dimensions"][derived_dimension] += 1
            if derived_label:
                detail["labels"][derived_label] += 1
            if derived_code:
                detail["codes"][derived_code] += 1
            detail["field_paths"][field_path] += 1
        for proposal_id in proposal_ids:
            claim_references.setdefault(proposal_id, set()).add(claim.claim_id)
    known = load_proposal_records(store)
    drafts = _load_vocabulary_drafts(store)
    rows = []
    triage_inputs = []
    for proposal_id, count in sorted(references.items(), key=lambda item: (-item[1], item[0])):
        record = known.get(proposal_id) or {}
        entry = record.get("entry") or {}
        derived = derived_details.get(proposal_id) or {}
        derived_labels = [value for value, _ in
                          (derived.get("labels") or Counter()).most_common()]
        derived_dimensions = [value for value, _ in
                              (derived.get("dimensions") or Counter()).most_common()]
        derived_codes = [value for value, _ in
                         (derived.get("codes") or Counter()).most_common()]
        source_labels = record.get("source_labels") or derived_labels
        draft = drafts.get(proposal_id) or {}
        row = {
            "proposal_id": proposal_id,
            "dimension": record.get("dimension") or (
                derived_dimensions[0] if derived_dimensions else "unknown"),
            "label": entry.get("label") or (
                source_labels[0] if source_labels else "Source term unavailable"),
            "code": entry.get("code") or (derived_codes[0] if derived_codes else None),
            "status": record.get("status") or "missing_record",
            "record_available": bool(record),
            "occurrences": count,
            "affected_claim_count": len(claim_references.get(proposal_id, set())),
            "source_labels": source_labels,
            "field_paths": [value for value, _ in
                            (derived.get("field_paths") or Counter()).most_common()],
            "decision_identity": record.get("decision_identity") or {},
            "draft_decision": draft,
        }
        rows.append(row)
        triage_inputs.append({
            **record,
            "proposal_id": proposal_id,
            "status": record.get("status") or "missing_record",
            "dimension": row["dimension"],
            "entry": {
                **entry,
                "code": row["code"] or "",
                "label": row["label"],
            },
            # Historical proposal pools retain every occurrence.  Review
            # priority follows references that remain active in this store.
            "occurrence_count": count,
        })
    triage_by_id = {
        item["proposal_id"]: item
        for item in triage_records(triage_inputs, {}, publication_frequency=5)
    }
    for row in rows:
        triage = triage_by_id.get(row["proposal_id"]) or {}
        row["triage_category"] = (
            "pipeline_remediation" if not row["record_available"]
            else triage.get("category") or "expert_priority"
        )
        row["triage_basis"] = (
            "The active proposal reference is missing its auditable source record."
            if not row["record_available"] else triage.get("triage_basis") or ""
        )
        row["recommended_action"] = (
            "Restore proposal lineage before semantic review."
            if not row["record_available"]
            else triage.get("recommended_action") or ""
        )
    try:
        identity = vocabulary_identity(VOCAB_ROOT)
    except (OSError, ValueError):
        identity = {"version": None, "fingerprint": None}
    all_rows = rows
    if q:
        needle = q.casefold()
        rows = [row for row in rows if needle in " ".join([
            row["proposal_id"], row["dimension"], row["label"],
            row.get("code") or "", " ".join(row["source_labels"]),
        ]).casefold()]
    if dimension != "all":
        rows = [row for row in rows if row["dimension"] == dimension]
    triage_categories = {
        "expert_priority", "auto_resolved", "auto_merge_duplicate",
        "structured_reprocess", "pipeline_remediation", "data_source_registry",
        "provisional_run_local",
    }
    if decision == "automatic":
        rows = [row for row in rows if row["triage_category"] in {
            "auto_resolved", "auto_merge_duplicate"}]
    elif decision == "internal":
        rows = [row for row in rows if row["triage_category"] in {
            "structured_reprocess", "pipeline_remediation"}]
    elif decision in triage_categories:
        rows = [row for row in rows if row["triage_category"] == decision]
    elif decision != "all":
        rows = [row for row in rows
                if (row["draft_decision"].get("action") or "undecided") == decision]
    page_data = _page(
        rows, page, page_size, path=f"/store/{slug}/vocabulary",
        query={"q": q, "dimension": dimension, "decision": decision},
    )
    triage_counts = Counter(row["triage_category"] for row in all_rows)
    return {
        "vocabulary_identity": identity, "proposals": rows,
        "proposal_count": len(all_rows), "proposal_references": sum(references.values()),
        "affected_claim_count": len(affected_claims),
        "unique_term_role_count": len({
            (row["dimension"], row["label"].strip().casefold()) for row in all_rows
        }),
        "unique_term_count": len({row["label"].strip().casefold() for row in all_rows}),
        "filtered_proposal_count": len(rows), "page_data": page_data,
        "missing_records": sum(row["status"] == "missing_record" for row in all_rows),
        "missing_record_references": sum(
            row["occurrences"] for row in all_rows
            if row["status"] == "missing_record"),
        "draft_decision_count": len(drafts),
        "triage_counts": dict(triage_counts),
        "expert_review_count": triage_counts.get("expert_priority", 0),
        "automatic_count": (
            triage_counts.get("auto_resolved", 0)
            + triage_counts.get("auto_merge_duplicate", 0)
        ),
        "internal_action_count": (
            triage_counts.get("structured_reprocess", 0)
            + triage_counts.get("pipeline_remediation", 0)
        ),
        "deferred_count": triage_counts.get("provisional_run_local", 0),
        "data_source_review_count": triage_counts.get("data_source_registry", 0),
        "dimensions": sorted({row["dimension"] for row in all_rows}),
        "vocab_q": q, "vocab_dimension": dimension, "vocab_decision": decision,
    }


@router.get("/store/{slug}/vocabulary")
def vocabulary_page(request: Request, slug: str, warning: str | None = None,
                    q: str = "", dimension: str = "all",
                    decision: str = "expert_priority",
                    page: int = 1, page_size: int = 50):
    store = _store_dir(request, slug)
    state = load_state(store)
    return _render(request, slug, "normalize", "stages/vocabulary.html", {
        **_vocabulary_inventory(
            store, q=q, dimension=dimension, decision=decision,
            page=page, page_size=page_size, slug=slug),
        "warning": warning, "prepared": None, "publication": None,
        "phase": state.phases.get("normalize"),
        "version_rows": _versions(state, [("Normalize (upstream)", "normalize")]),
    })


@router.post("/store/{slug}/vocabulary/triage")
def vocabulary_triage(request: Request, slug: str):
    """Apply deterministic, provenance-preserving vocabulary reductions."""
    from living_evidence.tools.normalize.merge_duplicate_proposals import (
        merge_duplicate_proposals,
    )
    from living_evidence.tools.normalize.reconcile_existing_vocab import (
        reconcile_existing_vocabulary,
    )
    from living_evidence.tools.normalize.vocab import VOCAB_ROOT

    store = _store_dir(request, slug)
    user = getattr(request.state, "user", None) or {}
    if request.app.state.auth_enabled and user.get("role") != "admin":
        raise HTTPException(403, "an administrator must apply automatic vocabulary triage")
    state = load_state(store)
    warning = None
    automatic_triage = None
    try:
        exact = reconcile_existing_vocabulary(store, VOCAB_ROOT, apply=True)
        duplicates = merge_duplicate_proposals(store, VOCAB_ROOT, apply=True)
        automatic_triage = {
            "exact_vocabulary_reconciliation": exact,
            "duplicate_proposal_merge": duplicates,
        }
    except (OSError, RuntimeError, ValueError) as exc:
        warning = f"Automatic vocabulary triage needs follow-up: {exc}"
    return _render(request, slug, "normalize", "stages/vocabulary.html", {
        **_vocabulary_inventory(store, decision="expert_priority", slug=slug),
        "warning": warning, "prepared": None, "publication": None,
        "automatic_triage": automatic_triage,
        "phase": state.phases.get("normalize"),
        "version_rows": _versions(state, [("Normalize (upstream)", "normalize")]),
    })


@router.post("/store/{slug}/vocabulary/recover")
def vocabulary_recover(request: Request, slug: str):
    from living_evidence.tools.normalize.recover_lineage import recover_proposal_lineage
    from living_evidence.tools.normalize.vocab import VOCAB_ROOT

    store = _store_dir(request, slug)
    state = load_state(store)
    warning = None
    recovery = None
    try:
        recovery = recover_proposal_lineage(
            store, VOCAB_ROOT, apply=True, allow_reconstruct=True)
    except (OSError, RuntimeError, ValueError) as exc:
        warning = f"Proposal lineage restoration failed: {exc}"
    return _render(request, slug, "normalize", "stages/vocabulary.html", {
        **_vocabulary_inventory(store, slug=slug),
        "warning": warning, "prepared": None, "publication": None,
        "recovery": recovery,
        "phase": state.phases.get("normalize"),
        "version_rows": _versions(state, [("Normalize (upstream)", "normalize")]),
    })


@router.post("/store/{slug}/vocabulary/prepare")
def vocabulary_prepare(request: Request, slug: str):
    from living_evidence.tools.normalize.prepare_vocab_review import prepare_vocab_review_inputs
    from living_evidence.tools.normalize.vocab import VOCAB_ROOT
    store = _store_dir(request, slug)
    state = load_state(store)
    warning = None
    try:
        prepared = prepare_vocab_review_inputs(store, VOCAB_ROOT)
        warning = None
    except (OSError, ValueError) as exc:
        prepared = None
        warning = f"Vocabulary review package preparation failed: {exc}"
    return _render(request, slug, "normalize", "stages/vocabulary.html", {
        **_vocabulary_inventory(store, slug=slug), "warning": warning, "prepared": prepared,
        "publication": None,
        "phase": state.phases.get("normalize"),
        "version_rows": _versions(state, [("Normalize (upstream)", "normalize")]),
    })


@router.post("/store/{slug}/vocabulary/decision")
def vocabulary_decision(
    request: Request, slug: str, proposal_id: str = Form(...),
    action: str = Form(...), code: str = Form(""), label: str = Form(""),
    synonyms: str = Form(""), rationale: str = Form(""),
):
    from living_evidence.tools.audit import write_artifact
    allowed = {"publish", "reject", "map_existing", "add_alias", "merge",
               "correct_dimension", "split", "quarantine", "defer"}
    if action not in allowed:
        raise HTTPException(400, "unsupported vocabulary decision")
    store = _store_dir(request, slug)
    inventory = _vocabulary_inventory(store)
    active_rows = {row["proposal_id"]: row for row in inventory["proposals"]}
    if proposal_id not in active_rows:
        raise HTTPException(404, "proposal is not active in this project")
    if not active_rows[proposal_id]["record_available"]:
        raise HTTPException(
            409, "restore the proposal lineage record before reviewing this candidate")
    drafts = _load_vocabulary_drafts(store)
    user = getattr(request.state, "user", None) or {}
    drafts[proposal_id] = {
        "action": action,
        "entry": {key: value for key, value in {
            "code": code.strip() or None,
            "label": label.strip() or None,
            "synonyms": [value.strip() for value in synonyms.split(";") if value.strip()],
        }.items() if value is not None and value != []},
        "rationale": rationale.strip(),
        "reviewer": user.get("name") or user.get("email") or "local-reviewer",
        "reviewed_at": _now(),
    }
    write_artifact(_vocabulary_draft_path(store), {
        "schema_version": 1, "updated_at": _now(), "decisions": drafts,
    })
    return RedirectResponse(f"/store/{slug}/vocabulary", status_code=303)


@router.post("/store/{slug}/vocabulary/publish")
def vocabulary_publish(request: Request, slug: str, mode: str = Form("preview")):
    from living_evidence.tools.audit import write_artifact
    from living_evidence.tools.normalize.prepare_vocab_review import prepare_vocab_review_inputs
    from living_evidence.tools.normalize.promote import apply_proposal_review
    from living_evidence.tools.normalize.reconcile_existing_vocab import _refresh_completion
    from living_evidence.tools.normalize.vocab import VOCAB_ROOT

    if mode not in {"preview", "apply"}:
        raise HTTPException(400, "publication mode must be preview or apply")
    user = getattr(request.state, "user", None) or {}
    if mode == "apply" and request.app.state.auth_enabled and user.get("role") != "admin":
        raise HTTPException(403, "an administrator must publish a vocabulary release")
    store = _store_dir(request, slug)
    state = load_state(store)
    warning = None
    try:
        prepared = prepare_vocab_review_inputs(store, VOCAB_ROOT)
        delta_path = Path(prepared["paths"]["proposal_delta"])
        delta = json.loads(delta_path.read_text(encoding="utf-8"))
        pools = sorted((store / "_audit" / "proposal-pools").glob("*.json"),
                       key=lambda path: (path.stat().st_mtime_ns, path.name))
        if pools:
            delta["pool_path"] = str(pools[-1])
        decisions = {}
        for proposal_id, draft in _load_vocabulary_drafts(store).items():
            if draft.get("action") == "publish":
                decisions[proposal_id] = {
                    "action": "publish", "entry": draft.get("entry") or {},
                    "reason": draft.get("rationale"),
                }
            elif draft.get("action") == "reject":
                decisions[proposal_id] = {
                    "action": "reject", "reason": draft.get("rationale"),
                }
        if not decisions:
            raise ValueError("record at least one publish or reject decision")
        publication = apply_proposal_review(
            {"delta": delta, "decisions": decisions}, VOCAB_ROOT,
            apply=mode == "apply", now=_now())
        if mode == "apply":
            receipt_path = (store / "_audit" / "vocabulary-review"
                            / prepared["run_id"] / "publication-receipt.json")
            publication["published_by"] = (
                user.get("name") or user.get("email") or "local-admin")
            publication["published_at"] = _now()
            try:
                publication["completion_gate_refresh"] = _refresh_completion(
                    store, VOCAB_ROOT, run_id=prepared["run_id"],
                    receipt_path=receipt_path)
            except (OSError, ValueError, RuntimeError) as exc:
                publication["completion_gate_refresh_error"] = str(exc)
                warning = (
                    "Vocabulary release was published. Completion Gate refresh "
                    f"requires follow-up: {exc}"
                )
            write_artifact(receipt_path, publication)
    except (OSError, ValueError, RuntimeError) as exc:
        prepared = None
        publication = None
        warning = f"Vocabulary publication failed: {exc}"
    return _render(request, slug, "normalize", "stages/vocabulary.html", {
        **_vocabulary_inventory(store, slug=slug), "warning": warning, "prepared": prepared,
        "publication": publication, "phase": state.phases.get("normalize"),
        "version_rows": _versions(state, [("Normalize (upstream)", "normalize")]),
    })


CANONICALIZE_DESCRIPTION = (
    "Builds PICO-grained CanonicalQuestion navigation groups while retaining "
    "contrast/time/analysis-specific quantitative compatibility groups. Numeric "
    "synthesis may combine Estimates only within one compatibility group.")


def _question_display_parts(label: str | None) -> list[dict[str, object]]:
    """Prepare a question label for readable, presentation-only emphasis."""
    clean = re.sub(r"\s*\[human\]\s*$", "", str(label or ""), flags=re.IGNORECASE).strip()
    parts: list[dict[str, object]] = []
    for part in re.split(r"(\s+vs\s+|\s*→\s*|\s+in\s+)", clean, flags=re.IGNORECASE):
        text = part.strip()
        if not text:
            continue
        operator = text.casefold()
        if operator == "vs":
            parts.append({"text": "VS", "emphasis": True})
        elif operator == "in":
            parts.append({"text": "IN", "emphasis": True})
        elif text == "→":
            parts.append({"text": "→", "emphasis": True})
        else:
            parts.append({"text": text, "emphasis": False})
    return parts


def _decorate_question_labels(questions: list[dict] | None) -> None:
    for question in questions or []:
        question["display_label_parts"] = _question_display_parts(question.get("label"))


def _synthesis_inventory(store: Path) -> dict:
    from living_evidence.tools.dashboard.build import assemble_payload
    from living_evidence.tools.claims.role import ROLES, claim_role
    claims, _ = _claim_inventory(store)
    payload = assemble_payload(store, claim_nodes=claims)
    questions = payload["questions"]
    _decorate_question_labels(questions)
    mismatch = payload["mismatch"]
    question_by_id = {question["question_id"]: question for question in questions}
    for cluster in mismatch.get("clusters", []):
        for comparison in cluster.get("comparison", []):
            question = question_by_id.get(comparison.get("question_id")) or {}
            comparison["question_label"] = question.get("label") or comparison.get(
                "question_id")
            comparison["question_label_parts"] = _question_display_parts(
                comparison["question_label"])
    status_counts: dict[str, int] = {}
    for question in questions:
        status = question.get("status") or "unknown"
        status_counts[status] = status_counts.get(status, 0) + 1
    agreement_counts: dict[str, int] = {}
    for cluster in mismatch.get("clusters", []):
        verdict = (cluster.get("agreement") or {}).get("verdict") or "unknown"
        agreement_counts[verdict] = agreement_counts.get(verdict, 0) + 1
    role_counts = {role: 0 for role in ROLES}
    active_claim_count = 0
    for claim in claims:
        active_claim_count += 1
        role = claim_role(claim)
        role_counts[role] = role_counts.get(role, 0) + 1
    return {
        "questions": questions, "question_status_counts": status_counts,
        "clusters": mismatch.get("clusters", []), "pairs": mismatch.get("pairs", []),
        "mismatch_threshold": mismatch.get("threshold"),
        "agreement_counts": agreement_counts,
        "active_claim_count": active_claim_count,
        "role_counts": role_counts,
        "synthesis_status": payload.get("synthesis_status") or {},
    }


def _synthesis_context(store: Path, state, *, result=None, mismatch_result=None,
                       filter_result=None, warning=None, next_stage=None,
                       form_config: dict | None = None,
                       synthesis_tab: str = "organize") -> dict:
    canonical_expected = (_replay_stage_inputs(store, "canonicalize")
                          if state.demo_kind == "checkpoint_replay" else {})
    mismatch_expected = (_replay_stage_inputs(store, "mismatch")
                         if state.demo_kind == "checkpoint_replay" else {})
    config = {
        "roles": canonical_expected.get("roles", "all"),
        "hierarchical": _as_bool(canonical_expected.get("hierarchical")),
        "allow_incomplete": _as_bool(canonical_expected.get("allow_incomplete")),
        "override_reason": canonical_expected.get("override_reason") or "",
        "threshold": mismatch_expected.get("threshold"),
        "mode": mismatch_expected.get("mode", "cluster"),
    }
    config.update(form_config or {})
    if filter_result:
        _decorate_question_labels(filter_result.get("questions"))
    return {
        "aggregate_phase": state.phases.get("aggregate"),
        "mismatch_phase": state.phases.get("mismatch"),
        "result": result, "mismatch_result": mismatch_result,
        "filter_result": filter_result, "warning": warning,
        "next_stage": next_stage,
        "synthesis_tab": synthesis_tab,
        "description": CANONICALIZE_DESCRIPTION,
        "mismatch_description": MISMATCH_DESCRIPTION,
        "form_config": config,
        "canonical_selected_roles": _canonical_roles(config["roles"]),
        "demo_canonical_inputs": canonical_expected,
        "demo_mismatch_inputs": mismatch_expected,
        "picos_options": _picos_options(store),
        **_synthesis_inventory(store),
        "version_rows": _versions(state, [
            ("Organize questions", "canonicalize"),
            ("Compare evidence", "mismatch"),
            ("Normalize (upstream)", "normalize")]),
    }


@router.get("/store/{slug}/canonicalize")
def canonicalize_page(request: Request, slug: str, warning: str | None = None):
    store = _store_dir(request, slug)
    state = load_state(store)
    return _render(request, slug, "canonicalize", "stages/canonicalize.html",
                   _synthesis_context(store, state, warning=warning))


def _run_canonicalize(request: Request, store: Path, hierarchical: bool = False, roles: str = "",
                      allow_incomplete: bool = False, override_reason: str | None = None):
    from living_evidence.tools.canonical.rollup import build_canonical_questions
    from living_evidence.tools.claims.role import parse_roles
    from living_evidence.tools.state.ledger import record_aggregate

    try:
        role_set = parse_roles(roles)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    try:
        result = build_canonical_questions(
            str(store), hierarchical=hierarchical, roles=role_set,
            allow_incomplete=allow_incomplete, override_reason=override_reason)
    except Exception as exc:
        from living_evidence.tools.normalize.resilience import NormalizationGateError
        if isinstance(exc, NormalizationGateError):
            raise HTTPException(409, str(exc)) from exc
        raise
    state = load_state(store)
    record_aggregate(state, result, now=_now())
    save_state(state, store)
    checkpoint_after(state, store, "canonicalize",
                     config={"hierarchical": hierarchical, "roles": roles or "all",
                             "allow_incomplete": allow_incomplete,
                             "override_reason": override_reason if allow_incomplete else None},
                     counts=result, now=_now())
    return state, result


@router.post("/store/{slug}/canonicalize")
def canonicalize_run(request: Request, slug: str, hierarchical: bool = Form(False),
                     roles: str = Form(""), allow_incomplete: bool = Form(False),
                     override_reason: str = Form("")):
    store = _store_dir(request, slug)
    state = load_state(store)
    expected = (_replay_stage_inputs(store, "canonicalize")
                if state.demo_kind == "checkpoint_replay" else {})
    mismatches = []
    if "roles" in expected and _canonical_roles(roles) != _canonical_roles(expected["roles"]):
        mismatches.append("outcome roles")
    if "hierarchical" in expected and hierarchical != _as_bool(expected["hierarchical"]):
        mismatches.append("hierarchical-rollup setting")
    if "allow_incomplete" in expected and allow_incomplete != _as_bool(expected["allow_incomplete"]):
        mismatches.append("incomplete-normalization setting")
    if ("override_reason" in expected and allow_incomplete
            and override_reason.strip() != str(expected.get("override_reason") or "").strip()):
        mismatches.append("override reason")
    submitted = {"roles": roles, "hierarchical": hierarchical,
                 "allow_incomplete": allow_incomplete, "override_reason": override_reason}
    if mismatches:
        return _render(request, slug, "canonicalize", "stages/canonicalize.html",
                       _synthesis_context(
                           store, state,
                           warning=_replay_configuration_warning(
                               "Canonical Question", mismatches),
                           form_config=submitted))
    replay = _load_demo_replay_stage(request, store, "canonicalize")
    if replay is not None:
        state = load_state(store)
        return _render(request, slug, "canonicalize", "stages/canonicalize.html",
                       _synthesis_context(
                           store, state, result=replay,
                       ))
    state, result = _run_canonicalize(
        request, store, hierarchical=hierarchical, roles=roles,
        allow_incomplete=allow_incomplete, override_reason=override_reason)
    return _render(request, slug, "canonicalize", "stages/canonicalize.html",
                   _synthesis_context(
                       store, state, result=result,
                   ))


MISMATCH_DESCRIPTION = ("Computes a facet-by-facet distance between every pair of CanonicalQuestions "
                       "and groups the close ones into same-question clusters, so you can see where "
                       "studies agree or disagree. Lower threshold = stricter about what counts as "
                       "\"the same question\".")


def _picos_options(store: Path) -> dict:
    from living_evidence.tools.mismatch.picos_filter import available_picos_values
    claims, _ = _claim_inventory(store)
    return available_picos_values(store, claim_nodes=claims)


@router.get("/store/{slug}/mismatch")
def mismatch_page(request: Request, slug: str, warning: str | None = None):
    store = _store_dir(request, slug)
    state = load_state(store)
    return _render(request, slug, "mismatch", "stages/canonicalize.html",
                   _synthesis_context(store, state, warning=warning,
                                      synthesis_tab="compare"))


def _run_mismatch(request: Request, store: Path, threshold: float = 0.25):
    from living_evidence.tools.mismatch.compute import build_distance_map
    from living_evidence.tools.mismatch.cluster import build_clusters
    from living_evidence.tools.state.ledger import record_mismatch

    dmap = build_distance_map(str(store), formal_only=True)
    clus = build_clusters(str(store), threshold=threshold)
    out = {"pairs": dmap["pairs"], "clusters": clus["clusters"],
           "threshold": clus["threshold"],
           "eligible_questions": clus["eligible_questions"],
           "excluded_questions": clus["excluded_questions"],
           "comparable_pairs": dmap["comparable_pairs"],
           "incomparable_pairs": dmap["incomparable_pairs"]}
    mm_dir = store / "mismatch"
    mm_dir.mkdir(parents=True, exist_ok=True)
    (mm_dir / "map.json").write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    conflicting = sum(1 for c in clus["clusters"] if c.get("agreement", {}).get("verdict") == "conflicting")
    result = {"pairs": len(dmap["pairs"]), "clusters": len(clus["clusters"]),
              "conflicting_clusters": conflicting,
              "eligible_questions": clus["eligible_questions"],
              "excluded_questions": len(clus["excluded_questions"]),
              "comparable_pairs": dmap["comparable_pairs"],
              "incomparable_pairs": dmap["incomparable_pairs"]}

    state = load_state(store)
    record_mismatch(state, result, now=_now())
    save_state(state, store)
    checkpoint_after(state, store, "mismatch", config={"threshold": threshold, "mode": "cluster"},
                     counts=result, now=_now())
    return state, result


def _run_picos_filter(request: Request, store: Path, criteria: dict[str, list[str]]):
    from living_evidence.tools.mismatch.picos_filter import filter_by_picos
    from living_evidence.tools.state.ledger import record_mismatch

    result = filter_by_picos(str(store), criteria)
    mm_dir = store / "mismatch"
    mm_dir.mkdir(parents=True, exist_ok=True)
    (mm_dir / "filter.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n",
                                        encoding="utf-8")

    state = load_state(store)
    counts = {"total_questions": result["total_questions"]}
    record_mismatch(state, counts, now=_now())
    save_state(state, store)
    checkpoint_after(state, store, "mismatch", config={"mode": "filter", "criteria": result["criteria"]},
                     counts=counts, now=_now())
    return state, result


@router.post("/store/{slug}/mismatch")
def mismatch_run(request: Request, slug: str, threshold: float = Form(0.25), mode: str = Form("cluster"),
                 picos_population: list[str] = Form([]), picos_intervention: list[str] = Form([]),
                 picos_comparator: list[str] = Form([]), picos_outcome: list[str] = Form([])):
    store = _store_dir(request, slug)

    state = load_state(store)
    expected = (_replay_stage_inputs(store, "mismatch")
                if state.demo_kind == "checkpoint_replay" else {})
    mismatches = []
    if "mode" in expected and mode != str(expected["mode"] or "cluster"):
        mismatches.append("comparison mode")
    if "threshold" in expected:
        try:
            threshold_matches = abs(threshold - float(expected["threshold"])) < 1e-9
        except (TypeError, ValueError):
            threshold_matches = False
        if not threshold_matches:
            mismatches.append("cluster threshold")
    if mismatches:
        return _render(request, slug, "canonicalize", "stages/canonicalize.html",
                       _synthesis_context(
                           store, state,
                           warning=_replay_configuration_warning(
                               "evidence-comparison", mismatches),
                           form_config={"threshold": threshold, "mode": mode},
                           synthesis_tab="compare"))

    replay = _load_demo_replay_stage(request, store, "mismatch")
    if replay is not None:
        state = load_state(store)
        return _render(request, slug, "mismatch", "stages/canonicalize.html",
                       _synthesis_context(
                           store, state, mismatch_result=replay,
                           next_stage={"message": "Saved comparison results are loaded. Continue to the Evidence Dashboard.",
                                       "links": [("Evidence Dashboard", f"/store/{slug}/dashboard")]},
                           synthesis_tab="compare",
                       ))

    if mode == "filter":
        criteria = {"population": picos_population, "intervention": picos_intervention,
                   "comparator": picos_comparator, "outcome": picos_outcome}
        state, filter_result = _run_picos_filter(request, store, criteria)
        return _render(request, slug, "mismatch", "stages/canonicalize.html",
                       _synthesis_context(store, state, filter_result=filter_result,
                                          synthesis_tab="compare"))

    state, result = _run_mismatch(request, store, threshold=threshold)
    return _render(request, slug, "mismatch", "stages/canonicalize.html",
                   _synthesis_context(
                       store, state, mismatch_result=result,
                       next_stage={"message": "Evidence comparison is complete. Continue to the Evidence Dashboard.",
                                   "links": [("Evidence Dashboard", f"/store/{slug}/dashboard")]},
                       synthesis_tab="compare",
                   ))


FIDELITY_DESCRIPTION = ("Compares each paper's headline (title + abstract) against what the full-text "
                       "claims actually support, and flags overclaiming, unsupported assertions, or "
                       "dropped caveats.")


@router.get("/store/{slug}/fidelity")
def fidelity_page(request: Request, slug: str, warning: str | None = None):
    return RedirectResponse(f"/store/{slug}/extract#fidelity", status_code=303)


def _run_fidelity(request: Request, store: Path):
    from living_evidence.tools.fidelity.run import run_fidelity
    from living_evidence.tools.fidelity.judge import FakeFidelityJudge
    from living_evidence.tools.state.ledger import record_fidelity

    cfg = _config(request)
    or_key = cfg.get("openrouter_api_key")
    judge_state = "on"
    fidelity_model = None
    if or_key:
        from living_evidence.agent.openrouter_fidelity import OpenRouterFidelityJudge
        fc = cfg.get("fidelity_judge", {})
        fidelity_model = fc.get("model") or "anthropic/claude-sonnet-4.6"
        judge = OpenRouterFidelityJudge(or_key, fidelity_model)
    else:
        judge = FakeFidelityJudge()
        judge_state = "off"

    with project_budget(store, cfg, "fidelity"):
        result = run_fidelity(str(store), judge, now=_now())
    state = load_state(store)
    record_fidelity(state, result, now=_now())
    save_state(state, store)
    checkpoint_after(state, store, "fidelity",
                     config={"judge": judge_state, "model": fidelity_model},
                     counts=result, now=_now())
    result["judge"] = judge_state
    return state, result


@router.post("/store/{slug}/fidelity")
def fidelity_run(request: Request, slug: str):
    store = _store_dir(request, slug)
    replay = _load_demo_replay_stage(request, store, "fidelity")
    if replay is not None:
        state = load_state(store)
        return _render(request, slug, "extract", "stages/extract.html", _extract_context(
            store, state, slug, fidelity_result=replay,
            next_stage={"message": "Saved abstract check results are loaded. Continue to Normalize.",
                        "links": [("Normalize", f"/store/{slug}/normalize")]},
        ))
    state, result = _run_fidelity(request, store)
    return _render(request, slug, "extract", "stages/extract.html", _extract_context(
        store, state, slug, fidelity_result=result,
        next_stage={"message": "The abstract check is complete. Continue to Normalize.",
                    "links": [("Normalize", f"/store/{slug}/normalize")]},
    ))


DASHBOARD_DESCRIPTION = ("Explore active claims, Canonical Questions, cross-study comparisons, "
                         "and advanced distance results in one portable evidence view.")


@router.get("/store/{slug}/dashboard")
def dashboard_page(request: Request, slug: str):
    store = _store_dir(request, slug)
    state = load_state(store)
    has_dashboard = (store / "dashboard.html").exists()
    return _render(request, slug, "dashboard", "stages/dashboard.html",
                   {"has_dashboard": has_dashboard, "result": None,
                    "description": DASHBOARD_DESCRIPTION,
                    "version_rows": _versions(state, [
                        ("Compare evidence (upstream)", "mismatch")])})


def _run_dashboard(request: Request, store: Path):
    from living_evidence.tools.dashboard.build import build_dashboard
    return build_dashboard(str(store))


@router.post("/store/{slug}/dashboard")
def dashboard_run(request: Request, slug: str):
    store = _store_dir(request, slug)
    replay = _load_demo_replay_stage(request, store, "dashboard")
    if replay is not None:
        state = load_state(store)
        return _render(request, slug, "dashboard", "stages/dashboard.html", {
            "has_dashboard": (store / "dashboard.html").is_file(),
            "result": replay, "description": DASHBOARD_DESCRIPTION,
            "version_rows": _versions(state, [
                ("Compare evidence (upstream)", "mismatch")]),
            "next_stage": {"message": "The saved evidence dashboard is loaded. The replay is complete.",
                           "links": [("Overview", f"/store/{slug}")]},
        })
    try:
        result = _run_dashboard(request, store)
    except (OSError, ValueError) as exc:
        state = load_state(store)
        return _render(request, slug, "dashboard", "stages/dashboard.html", {
            "has_dashboard": (store / "dashboard.html").exists(),
            "result": None,
            "description": DASHBOARD_DESCRIPTION,
            "version_rows": _versions(state, [
                ("Compare evidence (upstream)", "mismatch")]),
            "warning": f"Dashboard generation failed: {exc}",
        })
    state = load_state(store)
    return _render(request, slug, "dashboard", "stages/dashboard.html",
                   {"has_dashboard": True, "result": result, "description": DASHBOARD_DESCRIPTION,
                    "version_rows": _versions(state, [
                        ("Compare evidence (upstream)", "mismatch")]),
                    "next_stage": {"message": "This is the end of the pipeline for this run. Open "
                                              "the dashboard above, or check the Overview page.",
                                   "links": [("Overview", f"/store/{slug}")]}})
