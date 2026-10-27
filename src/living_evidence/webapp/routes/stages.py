"""Thin wrapper pages over the remaining pipeline stages: find, extract
(+ the manual-PDF-drop workflow), review, normalize, canonicalize, mismatch,
fidelity, dashboard. Each stage calls the same runner function + builds the
same LLM client objects `schema/cli.py` does from config.json, and records
a checkpoint afterward via the same `checkpoint_after` helper the CLI uses.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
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
    load_recorded_decisions,
    workload_counts,
)
from living_evidence.tools.claims.curation import active_claim_paths
from living_evidence.tools.schema.cli import _build_normalizer, checkpoint_after
from living_evidence.tools.schema.mdio import read_node
from living_evidence.tools.sources.fulltext_identity import normalize_doi, normalize_pmid
from living_evidence.tools.state.io import load_state, save_state, state_path
from living_evidence.tools.state.resume import imported_checkpoint_context
from living_evidence.webapp.versioning import version_rows as _version_rows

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
        return json.loads(cfg_path.read_text(encoding="utf-8"))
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


def _papers(store: Path, dirname: str) -> list[dict]:
    """List every study under `<store>/<dirname>/` for display: id, title,
    abstract text (`body`), and verification note -- lets a human see with
    their own eyes whether what was found is an abstract or a full paper."""
    out = []
    d = store / dirname
    if not d.is_dir():
        return out
    for f in sorted(d.glob("*.json")):
        try:
            study = read_node(f)
        except (ValueError, OSError):
            continue
        identifiers = dict(study.identifiers or {})
        pmid = normalize_pmid(identifiers.get("pmid"))
        doi = normalize_doi(identifiers.get("doi"))
        out.append({
            "study_id": study.study_id, "title": study.title or "(untitled)",
            "body": study.body or "(no abstract text captured)",
            "identifiers": identifiers, "pmid": pmid, "doi": doi,
            "pubmed_url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else None,
            "doi_url": f"https://doi.org/{quote(doi, safe='/')}" if doi else None,
            "verification_note": study.verification.note if study.verification else None,
            "needs_review": study.needs_review, "review_reasons": study.review_reasons,
            "screening_input": study.screening_input,
            "screening_input_sha256": study.screening_input_sha256,
        })
    return out


def _claim_inventory(store: Path) -> tuple[list, int]:
    claims = []
    read_errors = 0
    for path in active_claim_paths(store):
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
    assessments = classify_claims(
        claims, recorded_decisions=load_recorded_decisions(store, slug))
    workload = workload_counts(assessments.values(), raw_only=True)
    claim_counts: dict[str, int] = {}
    review_counts: dict[str, int] = {}
    for claim in claims:
        claim_counts[claim.study_id] = claim_counts.get(claim.study_id, 0) + 1
        if assessment_for_claim(assessments, claim)["human_review_required"]:
            review_counts[claim.study_id] = review_counts.get(claim.study_id, 0) + 1
    rows = []
    for study in studies:
        count = claim_counts.get(study["study_id"], 0)
        rows.append({
            "study_id": study["study_id"], "title": study["title"],
            "claim_count": count, "review_count": review_counts.get(study["study_id"], 0),
            "status": "with_claims" if count else "without_claims",
        })
    q_norm = q.strip().casefold()
    if q_norm:
        rows = [row for row in rows if q_norm in row["title"].casefold()
                or q_norm in row["study_id"].casefold()]
    if status in {"with_claims", "without_claims"}:
        rows = [row for row in rows if row["status"] == status]
    rows.sort(key=lambda row: (-row["claim_count"], row["title"].casefold()))
    return {
        "summary": {
            "studies": len(studies), "studies_with_claims": len(claim_counts),
            "studies_without_claims": max(0, len(studies) - len(claim_counts)),
            "claims": len(claims), "claims_needing_review": sum(review_counts.values()),
            "claims_needing_remediation": workload[REMEDIATION_REQUIRED],
            "normalization_governance": workload[NORMALIZATION_GOVERNANCE],
            "read_errors": read_errors,
        },
        "q": q, "status_filter": status,
        "page_data": _page(rows, page, page_size, path=f"/store/{slug}/extract",
                           query={"q": q, "status": status}),
    }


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
    assessments = classify_claims(
        claims, recorded_decisions=load_recorded_decisions(store, slug))
    workload = workload_counts(assessments.values(), raw_only=True)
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
    if status == "coded":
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

    imported = imported_checkpoint_context(state)
    counts = dict(imported.get("counts") or {}) if imported else {}
    if not counts:
        phase = state.phases.get("normalize")
        counts = dict(phase.counts) if phase else {}
    return {
        "summary": {
            "claims": len(claims), "claims_coded": counts.get("claims_coded"),
            "fields_coded": counts.get("fields_coded"),
            "fields_attempted": counts.get("fields_attempted"),
            "matched": counts.get("matched"), "proposed_new": counts.get("proposed_new"),
            "missing": counts.get("missing"),
            "raw_needs_review": counts.get("needs_review"),
            "human_review_required": workload[HUMAN_REQUIRED],
            "remediation_required": workload[REMEDIATION_REQUIRED],
            "normalization_governance": workload[NORMALIZATION_GOVERNANCE],
            "excluded_resolved": workload[EXCLUDED_RESOLVED],
            "informational_resolved": workload[INFORMATIONAL_RESOLVED],
            "technical_complete": counts.get("technical_complete"),
            "completion_gate_passed": counts.get("completion_gate_passed"),
            "completion_gate_reasons": list(counts.get("completion_gate_reasons") or []),
            "read_errors": read_errors,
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
    claims, read_errors = _claim_inventory(store)
    assessments = classify_claims(
        claims, recorded_decisions=load_recorded_decisions(store, store.name))
    counts = workload_counts(assessments.values(), raw_only=True)
    raw_flagged = sum(1 for assessment in assessments.values() if assessment["raw_flagged"])
    return {
        "review_summary": {
            "claims": len(claims),
            "raw_flagged": raw_flagged,
            "human_review_required": counts[HUMAN_REQUIRED],
            "remediation_required": counts[REMEDIATION_REQUIRED],
            "normalization_governance": counts[NORMALIZATION_GOVERNANCE],
            "excluded_resolved": counts[EXCLUDED_RESOLVED],
            "informational_resolved": counts[INFORMATIONAL_RESOLVED],
            "read_errors": read_errors,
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


def _find_context(request: Request, store: Path, state, default_query: str, result, warning=None):
    return {"phase": state.phases.get("find"), "default_query": default_query, "result": result,
            "description": FIND_DESCRIPTION, "warning": warning,
            "version_rows": _versions(state, [("Find (this stage)", "find")]),
            "accepted": _papers(store, "studies"), "queued": _papers(store, "_queue"),
            "rejected": _papers(store, "_rejected")}


@router.get("/store/{slug}/find")
def find_page(request: Request, slug: str, warning: str | None = None):
    store = _store_dir(request, slug)
    state = load_state(store)
    default_query = state.query or (state.protocol.scope_string if state.protocol else "")
    return _render(request, slug, "find", "stages/find.html",
                   _find_context(request, store, state, default_query, None, warning))


@router.post("/store/{slug}/find")
def find_run(request: Request, slug: str, query: str = Form(...), retmax: int = Form(25),
             focus: str = Form(""), mode: str = Form("live")):
    store = _store_dir(request, slug)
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
    from living_evidence.tools.digest.gate import SubprocessGate
    from living_evidence.tools.pipeline import find_digest as _find_digest
    from living_evidence.tools.find.relevance import ScreeningProtocol
    from living_evidence.tools.sources.design import resolve_excluded_tiers, resolve_focus_name
    from living_evidence.tools.state.ledger import record_run

    cfg = _config(request)
    gate_cmd = cfg.get("citation_verify_cmd")
    if not gate_cmd:
        raise HTTPException(400, "citation_verify_cmd not set in config.json (gate is mandatory)")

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
    gate = SubprocessGate(gate_cmd if isinstance(gate_cmd, list) else [gate_cmd])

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
    result = _find_digest.run_find_digest(records, trials, gate=gate, store_dir=str(store), judge=judge,
                                          query=query, scope=scope, excluded_tiers=excluded_tiers,
                                          review_min_confidence=rf.get("min_confidence",
                                                                       _find_digest.DEFAULT_REVIEW_MIN_CONFIDENCE),
                                          retrieval_audit=retrieval_audit)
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


@router.get("/store/{slug}/extract")
def extract_page(request: Request, slug: str, warning: str | None = None,
                 q: str = "", status: str = "all", page: int = 1, page_size: int = 25):
    store = _store_dir(request, slug)
    state = load_state(store)
    inventory = _extract_inventory(
        store, q=q, status=status, page=page, page_size=page_size, slug=slug)
    return _render(request, slug, "extract", "stages/extract.html",
                   {"phase": state.phases.get("extract"), "result": None, "warning": warning,
                    "description": EXTRACT_DESCRIPTION,
                    **inventory,
                    "version_rows": _versions(state, [("Extract (this stage)", "extract"),
                                                       ("Find (upstream)", "find")])})


def _run_extract(request: Request, store: Path):
    from living_evidence.tools.pipeline.extract_run import run_extract
    from living_evidence.tools.sources import pmc_cloud, pubmed
    from living_evidence.tools.state.ledger import record_extract

    cfg = _config(request)
    or_key = cfg.get("openrouter_api_key")
    if not or_key:
        raise HTTPException(400, "openrouter_api_key not set; extraction needs an LLM backend")
    api_key = cfg.get("ncbi_api_key")

    state = load_state(store)
    scope = state.protocol.scope_string if state.protocol else None

    from living_evidence.agent.dual_extractor import DualExtractorReconciler
    ex = cfg.get("extract", {})
    chunking = ex.get("chunking", {})
    extractor = DualExtractorReconciler(
        api_key=or_key, a_model=ex.get("extractor_a_model", "anthropic/claude-haiku-4.5"),
        b_model=ex.get("extractor_b_model", "google/gemini-3-flash-preview"),
        judge_model=ex.get("judge_model", "anthropic/claude-sonnet-4.6"),
        max_chunk_chars=int(chunking.get("max_chars", 12000)),
        overlap_chars=int(chunking.get("overlap_chars", 1200)),
        max_chunks=int(chunking.get("max_chunks", 64)))

    from living_evidence.agent.dual_verifier import DualVerifier
    vf = cfg.get("verify", {})
    verifier = None if vf.get("enabled") is False else DualVerifier(
        api_key=or_key,
        verifier_a_model=vf.get("verifier_a_model", ex.get("extractor_a_model", "anthropic/claude-haiku-4.5")),
        verifier_b_model=vf.get("verifier_b_model", ex.get("extractor_b_model", "google/gemini-3-flash-preview")),
        judge_model=vf.get("judge_model", ex.get("judge_model", "anthropic/claude-sonnet-4.6")))

    result = run_extract(str(store), extractor, scope=scope, fetch=pubmed._default_fetch,
                         api_key=api_key, verifier=verifier,
                         pmc_cloud_fetch=pmc_cloud._default_fetch,
                         unpaywall_email=cfg.get("unpaywall_email"))
    record_extract(state, result, now=_now())
    save_state(state, store)
    checkpoint_after(state, store, "extract",
                     config={"extractor_a_model": ex.get("extractor_a_model", "anthropic/claude-haiku-4.5"),
                             "extractor_b_model": ex.get("extractor_b_model", "google/gemini-3-flash-preview"),
                             "judge_model": ex.get("judge_model", "anthropic/claude-sonnet-4.6"),
                             "chunking": chunking,
                             "verify_enabled": vf.get("enabled") is not False},
                     counts=result, now=_now())
    return state, result


def _extract_next_stage(slug: str, result: dict) -> dict:
    if result.get("fulltext_errors"):
        return {"message": (f"{len(result['fulltext_errors'])} full-text acquisitions failed "
                            "transiently or technically; retry Extract before treating this "
                            "stage as complete."),
                "links": [("Review available claims", f"/store/{slug}/review")]}
    if result.get("needs_fulltext"):
        return {"message": (f"{len(result['needs_fulltext'])} studies need full text -- drop PDFs "
                            "below, or move on and come back later."),
                "links": [("Review (optional)", f"/store/{slug}/review"),
                         ("Normalize", f"/store/{slug}/normalize")]}
    return {"message": "Extract is done. Optionally review the claims, or move straight to Normalize.",
           "links": [("Review (optional)", f"/store/{slug}/review"),
                     ("Normalize", f"/store/{slug}/normalize")]}


@router.post("/store/{slug}/extract")
def extract_run(request: Request, slug: str):
    store = _store_dir(request, slug)
    replay = _load_demo_replay_stage(request, store, "extract")
    if replay is not None:
        state = load_state(store)
        inventory = _extract_inventory(
            store, q="", status="all", page=1, page_size=25, slug=slug)
        return _render(request, slug, "extract", "stages/extract.html", {
            "phase": state.phases.get("extract"), "result": replay,
            "description": EXTRACT_DESCRIPTION, **inventory,
            "version_rows": _versions(state, [("Extract (this stage)", "extract"),
                                                ("Find (upstream)", "find")]),
            "next_stage": {"message": "Saved extraction results are loaded. Continue to Normalize.",
                           "links": [("Normalize", f"/store/{slug}/normalize")]},
        })
    state, result = _run_extract(request, store)
    inventory = _extract_inventory(
        store, q="", status="all", page=1, page_size=25, slug=slug)
    return _render(request, slug, "extract", "stages/extract.html",
                   {"phase": state.phases.get("extract"), "result": result,
                    "description": EXTRACT_DESCRIPTION,
                    **inventory,
                    "version_rows": _versions(state, [("Extract (this stage)", "extract"),
                                                       ("Find (upstream)", "find")]),
                    "next_stage": _extract_next_stage(slug, result)})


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
    inventory = _extract_inventory(
        store, q="", status="all", page=1, page_size=25, slug=slug)
    return _render(request, slug, "extract", "stages/extract.html",
                   {"phase": state.phases.get("extract"), "result": extract_result,
                    "ingest_result": ingest_result, "description": EXTRACT_DESCRIPTION,
                    **inventory,
                    "version_rows": _versions(state, [("Extract (this stage)", "extract"),
                                                       ("Find (upstream)", "find")]),
                    "next_stage": _extract_next_stage(slug, extract_result)})


# ---- review -----------------------------------------------------------------

REVIEW_DESCRIPTION = ("Resolve the claims that require a scientific judgment. Pipeline remediation "
                     "and normalization-governance items remain in their respective workflows.")


@router.get("/store/{slug}/review")
def review_page(request: Request, slug: str, warning: str | None = None):
    store = _store_dir(request, slug)
    review_files = sorted(store.glob("review-*.html"))
    return _render(request, slug, "review", "stages/review.html",
                   {"review_html": review_files[0].name if review_files else None, "imported": None,
                    "description": REVIEW_DESCRIPTION, "warning": warning,
                    **_review_workload_inventory(store)})


@router.post("/store/{slug}/review/generate")
def review_generate(request: Request, slug: str):
    from living_evidence.tools.review.generate import generate_review_html
    store = _store_dir(request, slug)
    try:
        generate_review_html(str(store), slug=slug, human_only=True)
    except (OSError, ValueError) as exc:
        review_files = sorted(store.glob("review-*.html"))
        return _render(request, slug, "review", "stages/review.html", {
            "review_html": review_files[0].name if review_files else None,
            "imported": None, "description": REVIEW_DESCRIPTION,
            "warning": f"Review page generation failed: {exc}",
            **_review_workload_inventory(store),
        })
    return RedirectResponse(f"/store/{slug}/review", status_code=303)


@router.post("/store/{slug}/review/import")
async def review_import(request: Request, slug: str, file: UploadFile):
    from living_evidence.tools.review.reviews_io import import_reviews, reviews_path
    from living_evidence.tools.review.overlay import Overlay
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
    for cf in active_claim_paths(store):
        present.add(read_node(cf).content_key)
    present.discard(None)
    ov = Overlay.load(reviews_path(store, slug))
    rollup = ov.rollup(present)

    state = load_state(store)
    record_review(state, rollup, now=_now())
    save_state(state, store)
    checkpoint_after(state, store, "reviews-import", config={"file": file.filename}, counts=rollup, now=_now())

    review_files = sorted(store.glob("review-*.html"))
    return _render(request, slug, "review", "stages/review.html",
                   {"review_html": review_files[0].name if review_files else None,
                    "imported": {"counts": counts, "rollup": rollup}, "description": REVIEW_DESCRIPTION,
                    **_review_workload_inventory(store),
                    "next_stage": {"message": "Reviews imported. Move on to Normalize.",
                                   "links": [("Normalize", f"/store/{slug}/normalize")]}})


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
    replay = _load_demo_replay_stage(request, store, "normalize")
    if replay is not None:
        state = load_state(store)
        inventory = _normalize_inventory(
            store, state, q="", status="all", page=1, page_size=25, slug=slug)
        return _render(request, slug, "normalize", "stages/normalize.html", {
            "phase": state.phases.get("normalize"), "result": replay,
            "description": NORMALIZE_DESCRIPTION, **inventory,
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
                    **inventory,
                    "version_rows": _versions(state, [("Normalize (this stage)", "normalize"),
                                                       ("Extract (upstream)", "extract")]),
                    "next_stage": ({"message": "Normalize passed the completion gate. Move on to Canonicalize.",
                                    "links": [("Canonicalize", f"/store/{slug}/canonicalize")]}
                                   if result.get("completion_gate_passed") else
                                   {"message": "Normalize is incomplete. Review the result and resume Normalize; Canonicalize is blocked.",
                                    "links": [("Run Normalize again", f"/store/{slug}/normalize")]})})


CANONICALIZE_DESCRIPTION = (
    "Builds PICO-grained CanonicalQuestion navigation groups while retaining "
    "contrast/time/analysis-specific quantitative compatibility groups. Numeric "
    "synthesis may combine Estimates only within one compatibility group.")


@router.get("/store/{slug}/canonicalize")
def canonicalize_page(request: Request, slug: str, warning: str | None = None):
    store = _store_dir(request, slug)
    state = load_state(store)
    return _render(request, slug, "canonicalize", "stages/canonicalize.html",
                   {"phase": state.phases.get("aggregate"), "result": None, "warning": warning,
                    "description": CANONICALIZE_DESCRIPTION,
                    "version_rows": _versions(state, [("Canonicalize (this stage)", "canonicalize"),
                                                       ("Normalize (upstream)", "normalize")])})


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
    replay = _load_demo_replay_stage(request, store, "canonicalize")
    if replay is not None:
        state = load_state(store)
        return _render(request, slug, "canonicalize", "stages/canonicalize.html", {
            "phase": state.phases.get("aggregate"), "result": replay,
            "description": CANONICALIZE_DESCRIPTION,
            "version_rows": _versions(state, [("Canonicalize (this stage)", "canonicalize"),
                                                ("Normalize (upstream)", "normalize")]),
            "next_stage": {"message": "Saved canonical questions are loaded. Continue to Mismatch.",
                           "links": [("Mismatch", f"/store/{slug}/mismatch")]},
        })
    state, result = _run_canonicalize(
        request, store, hierarchical=hierarchical, roles=roles,
        allow_incomplete=allow_incomplete, override_reason=override_reason)
    return _render(request, slug, "canonicalize", "stages/canonicalize.html",
                   {"phase": state.phases.get("aggregate"), "result": result,
                    "description": CANONICALIZE_DESCRIPTION,
                    "version_rows": _versions(state, [("Canonicalize (this stage)", "canonicalize"),
                                                       ("Normalize (upstream)", "normalize")]),
                    "next_stage": {"message": "Canonicalize is done. Move on to Mismatch.",
                                   "links": [("Mismatch", f"/store/{slug}/mismatch")]}})


MISMATCH_DESCRIPTION = ("Computes a facet-by-facet distance between every pair of CanonicalQuestions "
                       "and groups the close ones into same-question clusters, so you can see where "
                       "studies agree or disagree. Lower threshold = stricter about what counts as "
                       "\"the same question\".")


def _picos_options(store: Path) -> dict:
    from living_evidence.tools.mismatch.picos_filter import available_picos_values
    return available_picos_values(store)


@router.get("/store/{slug}/mismatch")
def mismatch_page(request: Request, slug: str, warning: str | None = None):
    store = _store_dir(request, slug)
    state = load_state(store)
    return _render(request, slug, "mismatch", "stages/mismatch.html",
                   {"phase": state.phases.get("mismatch"), "result": None, "warning": warning,
                    "description": MISMATCH_DESCRIPTION, "filter_result": None,
                    "picos_options": _picos_options(store),
                    "version_rows": _versions(state, [("Mismatch (this stage)", "mismatch"),
                                                       ("Canonicalize (upstream)", "canonicalize")])})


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

    replay = _load_demo_replay_stage(request, store, "mismatch")
    if replay is not None:
        state = load_state(store)
        return _render(request, slug, "mismatch", "stages/mismatch.html", {
            "phase": state.phases.get("mismatch"), "result": replay, "filter_result": None,
            "description": MISMATCH_DESCRIPTION, "picos_options": _picos_options(store),
            "version_rows": _versions(state, [("Mismatch (this stage)", "mismatch"),
                                                ("Canonicalize (upstream)", "canonicalize")]),
            "next_stage": {"message": "Saved comparison results are loaded. Continue to Fidelity.",
                           "links": [("Fidelity", f"/store/{slug}/fidelity")]},
        })

    if mode == "filter":
        criteria = {"population": picos_population, "intervention": picos_intervention,
                   "comparator": picos_comparator, "outcome": picos_outcome}
        state, filter_result = _run_picos_filter(request, store, criteria)
        return _render(request, slug, "mismatch", "stages/mismatch.html",
                       {"phase": state.phases.get("mismatch"), "result": None,
                        "filter_result": filter_result, "description": MISMATCH_DESCRIPTION,
                        "picos_options": _picos_options(store),
                        "version_rows": _versions(state, [("Mismatch (this stage)", "mismatch"),
                                                           ("Canonicalize (upstream)", "canonicalize")]),
                        "next_stage": {"message": "Filter applied. Move on to Fidelity.",
                                       "links": [("Fidelity", f"/store/{slug}/fidelity")]}})

    state, result = _run_mismatch(request, store, threshold=threshold)
    return _render(request, slug, "mismatch", "stages/mismatch.html",
                   {"phase": state.phases.get("mismatch"), "result": result, "filter_result": None,
                    "description": MISMATCH_DESCRIPTION, "picos_options": _picos_options(store),
                    "version_rows": _versions(state, [("Mismatch (this stage)", "mismatch"),
                                                       ("Canonicalize (upstream)", "canonicalize")]),
                    "next_stage": {"message": "Mismatch is done. Move on to Fidelity.",
                                   "links": [("Fidelity", f"/store/{slug}/fidelity")]}})


FIDELITY_DESCRIPTION = ("Compares each paper's headline (title + abstract) against what the full-text "
                       "claims actually support, and flags overclaiming, unsupported assertions, or "
                       "dropped caveats.")


@router.get("/store/{slug}/fidelity")
def fidelity_page(request: Request, slug: str, warning: str | None = None):
    store = _store_dir(request, slug)
    state = load_state(store)
    return _render(request, slug, "fidelity", "stages/fidelity.html",
                   {"phase": state.phases.get("fidelity"), "result": None, "warning": warning,
                    "description": FIDELITY_DESCRIPTION,
                    "version_rows": _versions(state, [("Fidelity (this stage)", "fidelity"),
                                                       ("Extract (upstream)", "extract")])})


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
        return _render(request, slug, "fidelity", "stages/fidelity.html", {
            "phase": state.phases.get("fidelity"), "result": replay,
            "description": FIDELITY_DESCRIPTION,
            "version_rows": _versions(state, [("Fidelity (this stage)", "fidelity"),
                                                ("Extract (upstream)", "extract")]),
            "next_stage": {"message": "Saved fidelity results are loaded. Continue to Dashboard.",
                           "links": [("Dashboard", f"/store/{slug}/dashboard")]},
        })
    state, result = _run_fidelity(request, store)
    return _render(request, slug, "fidelity", "stages/fidelity.html",
                   {"phase": state.phases.get("fidelity"), "result": result,
                    "description": FIDELITY_DESCRIPTION,
                    "version_rows": _versions(state, [("Fidelity (this stage)", "fidelity"),
                                                       ("Extract (upstream)", "extract")]),
                    "next_stage": {"message": "Fidelity is done. Move on to build the Dashboard.",
                                   "links": [("Dashboard", f"/store/{slug}/dashboard")]}})


DASHBOARD_DESCRIPTION = "Builds the final self-contained dashboard.html summarizing everything above."


@router.get("/store/{slug}/dashboard")
def dashboard_page(request: Request, slug: str):
    store = _store_dir(request, slug)
    has_dashboard = (store / "dashboard.html").exists()
    return _render(request, slug, "dashboard", "stages/dashboard.html",
                   {"has_dashboard": has_dashboard, "result": None, "description": DASHBOARD_DESCRIPTION})


def _run_dashboard(request: Request, store: Path):
    from living_evidence.tools.dashboard.build import build_dashboard
    return build_dashboard(str(store))


@router.post("/store/{slug}/dashboard")
def dashboard_run(request: Request, slug: str):
    store = _store_dir(request, slug)
    replay = _load_demo_replay_stage(request, store, "dashboard")
    if replay is not None:
        return _render(request, slug, "dashboard", "stages/dashboard.html", {
            "has_dashboard": (store / "dashboard.html").is_file(),
            "result": replay, "description": DASHBOARD_DESCRIPTION,
            "next_stage": {"message": "The saved evidence dashboard is loaded. The replay is complete.",
                           "links": [("Overview", f"/store/{slug}")]},
        })
    try:
        result = _run_dashboard(request, store)
    except (OSError, ValueError) as exc:
        return _render(request, slug, "dashboard", "stages/dashboard.html", {
            "has_dashboard": (store / "dashboard.html").exists(),
            "result": None,
            "description": DASHBOARD_DESCRIPTION,
            "warning": f"Dashboard generation failed: {exc}",
        })
    return _render(request, slug, "dashboard", "stages/dashboard.html",
                   {"has_dashboard": True, "result": result, "description": DASHBOARD_DESCRIPTION,
                    "next_stage": {"message": "This is the end of the pipeline for this run. Open "
                                              "the dashboard above, or check the Overview page.",
                                   "links": [("Overview", f"/store/{slug}")]}})
