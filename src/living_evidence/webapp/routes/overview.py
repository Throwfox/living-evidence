"""Store overview -- the web equivalent of `LE status`."""
from __future__ import annotations

from pathlib import Path

from living_evidence.tools.claims.curation import active_claim_paths

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse

from living_evidence.tools.review.workload import (
    HUMAN_REQUIRED,
    NORMALIZATION_GOVERNANCE,
    REMEDIATION_REQUIRED,
    classify_claims,
    human_review_candidate_paths,
    load_recorded_decisions,
    workload_counts,
)
from living_evidence.tools.schema.mdio import read_node
from living_evidence.tools.state.io import load_state, state_path
from living_evidence.tools.state.ledger import PHASES, PhaseState, PhaseStatus
from living_evidence.tools.state.materialized import effective_phase, materialized_facts
from living_evidence.tools.state.resume import imported_checkpoint_context, imported_resume_stage

router = APIRouter()


def store_dir(request: Request, slug: str) -> Path:
    store = request.app.state.stores_root / slug
    if not state_path(store).exists():
        raise HTTPException(404, f"no store named {slug!r}")
    return store


def _phase_status(state, name: str, store: Path | None = None,
                  facts: dict | None = None) -> str:
    phase = (effective_phase(state, store, name, facts)
             if store is not None else state.phases.get(name))
    return phase.status.value if phase else "pending"


def _workflow(state, has_dashboard: bool, resume_stage: str | None = None,
              human_review_required: int = 0,
              normalization_governance: int = 0, *, store: Path | None = None,
              facts: dict | None = None) -> list[dict[str, str]]:
    protocol_ready = state.protocol is not None
    resume_order = {
        "find": 1, "extract": 2, "fidelity": 3, "normalize": 4, "normalize_review": 4,
        "canonicalize": 5, "aggregate": 5, "mismatch": 6, "dashboard": 7,
    }.get(resume_stage or "", 0)
    find_done = _phase_status(state, "find", store, facts) == "done" or resume_order >= 2
    extract_done = _phase_status(state, "extract", store, facts) == "done" or resume_order >= 3
    fidelity_done = _phase_status(state, "fidelity", store, facts) == "done"
    normalize_phase = (effective_phase(state, store, "normalize", facts)
                       if store is not None else state.phases.get("normalize"))
    normalize_complete = bool(
        _phase_status(state, "normalize", store, facts) == "done"
        or (normalize_phase and normalize_phase.counts.get("technical_complete"))
    )

    if protocol_ready:
        protocol_status, protocol_detail = "complete", "Research scope saved"
    else:
        protocol_status, protocol_detail = "current", "Define the question and evidence scope"

    if find_done:
        find_status, find_detail = "complete", "Study search and screening run"
    elif protocol_ready:
        find_status, find_detail = "current", "Search and screen studies against the protocol"
    else:
        find_status, find_detail = "upcoming", "Search after setting the protocol"

    if extract_done:
        extract_status, extract_detail = "complete", "Claims extracted from available full text"
    elif find_done:
        extract_status, extract_detail = "current", "Extract claims from accessible full-text studies"
    else:
        extract_status, extract_detail = "upcoming", "Requires screened studies and full text"

    review_done = _phase_status(state, "review", store, facts) == "done" or not human_review_required
    if extract_done and human_review_required:
        extract_status, extract_detail = "current", f"Extraction complete; {human_review_required} claims await scientific review"
    elif extract_done and not fidelity_done:
        extract_status, extract_detail = "current", "Extraction complete; headline-to-evidence fidelity check is ready"
    elif extract_done and review_done:
        extract_status, extract_detail = "complete", "Extraction, required claim review, and fidelity check complete"

    if normalize_complete:
        normalize_status, normalize_detail = "complete", "Terminology normalization run is available"
    elif extract_done:
        normalize_status, normalize_detail = "current", "Normalize extracted terminology"
    else:
        normalize_status, normalize_detail = "upcoming", "Available after claim extraction"

    if normalize_complete and normalization_governance:
        vocabulary_status, vocabulary_detail = "current", f"Review {normalization_governance} terminology-governance items"
    elif normalize_complete:
        vocabulary_status, vocabulary_detail = "complete", "Vocabulary governance is current"
    else:
        vocabulary_status, vocabulary_detail = "upcoming", "Available after normalization"

    aggregate_done = _phase_status(state, "aggregate", store, facts) == "done"
    if aggregate_done:
        organize_status, organize_detail = "complete", "Canonical Questions organized"
    elif normalize_complete and not normalization_governance:
        organize_status, organize_detail = "current", "Organize normalized claims into Canonical Questions"
    else:
        organize_status, organize_detail = "upcoming", "Available after vocabulary review"

    mismatch_done = _phase_status(state, "mismatch", store, facts) == "done"
    if mismatch_done:
        compare_status, compare_detail = "complete", "Evidence comparisons recorded"
    elif aggregate_done:
        compare_status, compare_detail = "current", "Compare evidence across Canonical Questions"
    else:
        compare_status, compare_detail = "upcoming", "Available after questions are organized"

    if has_dashboard:
        explore_status, explore_detail = "complete", "Evidence dashboard is ready"
    elif mismatch_done:
        explore_status, explore_detail = "current", "Build the evidence view"
    else:
        explore_status, explore_detail = "upcoming", "Available as synthesis results are prepared"

    if mismatch_done:
        synthesis_status, synthesis_detail = "complete", "Canonical Questions and evidence comparisons are available"
    elif aggregate_done:
        synthesis_status, synthesis_detail = "current", "Compare evidence across the organized Canonical Questions"
    elif organize_status == "current":
        synthesis_status, synthesis_detail = "current", organize_detail
    else:
        synthesis_status, synthesis_detail = "upcoming", organize_detail

    return [
        {"label": "Define the question", "status": protocol_status, "detail": protocol_detail,
         "href": "protocol"},
        {"label": "Find & screen studies", "status": find_status, "detail": find_detail,
         "href": "find"},
        {"label": "Extract & review evidence", "status": extract_status, "detail": extract_detail,
         "href": "extract"},
        {"label": "Normalize terms", "status": normalize_status, "detail": normalize_detail,
         "href": "normalize"},
        {"label": "Review vocabulary", "status": vocabulary_status, "detail": vocabulary_detail,
         "href": "vocabulary"},
        {"label": "Synthesize evidence", "status": synthesis_status, "detail": synthesis_detail,
         "href": "canonicalize"},
        {"label": "Evidence Dashboard", "status": explore_status, "detail": explore_detail,
         "href": "dashboard"},
    ]


def _next_step(state, slug: str, has_dashboard: bool,
               resume_stage: str | None = None,
               normalization_governance: int = 0, *, store: Path | None = None,
               facts: dict | None = None) -> dict[str, str | None]:
    if state.protocol is None:
        return {
            "title": "Set up your research protocol",
            "description": "Define your research question and scope. This guides study retrieval and relevance screening.",
            "button": "Set up protocol",
            "href": f"/store/{slug}/protocol",
        }
    imported_steps = {
        "find": ("Find and screen studies", "Continue the imported project at study retrieval and screening.",
                 "Find studies", "find"),
        "extract": ("Extract claims from full text", "Continue the imported project at evidence extraction.",
                    "Review studies & extract", "extract"),
        "normalize": ("Normalize study terminology", "Continue the imported project at terminology normalization and complete its recorded gate.",
                      "Normalize claims", "normalize"),
        "normalize_review": ("Review normalization results", "The normalization run is technically complete. Review its completion-gate findings and normalized claims.",
                             "Review results", "normalize"),
        "canonicalize": ("Organize claims into research questions", "Continue the imported project by organizing normalized claims.",
                         "Organize evidence", "canonicalize"),
        "aggregate": ("Organize claims into research questions", "Continue the imported project by organizing normalized claims.",
                      "Organize evidence", "canonicalize"),
        "mismatch": ("Compare evidence across studies", "Continue the imported project with question and evidence comparison.",
                     "Compare evidence", "canonicalize#compare"),
        "fidelity": ("Check headline-to-evidence fidelity", "Continue the imported project with the fidelity assessment.",
                     "Run fidelity check", "extract#fidelity"),
        "dashboard": ("Explore your evidence synthesis", "Build the dashboard for the imported project.",
                      "Build dashboard", "dashboard"),
    }
    if resume_stage in imported_steps and not (
        resume_stage in {"normalize", "normalize_review"}
        and state.phases.get("normalize")
        and state.phases["normalize"].counts.get("technical_complete")
    ):
        title, description, button, page = imported_steps[resume_stage]
        return {"title": title, "description": description, "button": button,
                "href": f"/store/{slug}/{page}"}
    if _phase_status(state, "find", store, facts) != "done":
        return {
            "title": "Find and screen studies",
            "description": "Run the search from your protocol. Relevance screening and citation verification are handled as separate checks.",
            "button": "Find studies",
            "href": f"/store/{slug}/find",
        }
    if _phase_status(state, "extract", store, facts) != "done":
        return {
            "title": "Extract claims from full text",
            "description": "Claims are extracted from usable full-text sources; studies without full text remain visible for follow-up.",
            "button": "Review studies & extract",
            "href": f"/store/{slug}/extract",
        }
    if _phase_status(state, "fidelity", store, facts) != "done":
        return {
            "title": "Check headline-to-evidence fidelity",
            "description": "Compare each study headline with the claims supported by its extracted full text.",
            "button": "Run fidelity check",
            "href": f"/store/{slug}/extract#fidelity",
        }
    normalize_phase = (effective_phase(state, store, "normalize", facts)
                       if store is not None else state.phases.get("normalize"))
    normalize_complete = bool(
        _phase_status(state, "normalize", store, facts) == "done"
        or (normalize_phase and normalize_phase.counts.get("technical_complete"))
    )
    if not normalize_complete:
        return {
            "title": "Normalize study terminology",
            "description": "Map extracted terms to the project vocabularies while retaining the original labels.",
            "button": "Normalize claims",
            "href": f"/store/{slug}/normalize",
        }
    if normalization_governance:
        return {
            "title": "Review vocabulary proposals",
            "description": f"Resolve {normalization_governance} terminology-governance items before organizing evidence.",
            "button": "Review vocabulary",
            "href": f"/store/{slug}/vocabulary",
        }
    for phase, title, description, button, page in (
        ("aggregate", "Organize claims into research questions",
         "Group compatible evidence without collapsing distinct estimates.",
         "Organize evidence", "canonicalize"),
        ("mismatch", "Compare evidence across studies",
         "Explore how closely the studies address comparable research questions.",
         "Compare evidence", "mismatch"),
    ):
        if _phase_status(state, phase, store, facts) != "done":
            return {
                "title": title,
                "description": description,
                "button": button,
                "href": f"/store/{slug}/{page}",
            }
    if not has_dashboard:
        return {
            "title": "Explore your evidence synthesis",
            "description": "Build the evidence view to review organized questions, comparisons, and study fidelity.",
            "button": "Build evidence view",
            "href": f"/store/{slug}/dashboard",
        }
    return {
        "title": "Your evidence view is ready",
        "description": "Open the evidence view to explore the current synthesis.",
        "button": "Open evidence view",
        "href": f"/store/{slug}/files/dashboard.html",
    }


def _count_json(directory: Path) -> int:
    return sum(1 for path in directory.glob("*.json") if path.is_file())


def _evidence_snapshot(store: Path, state, *, imported: bool = False) -> tuple[dict, list[dict[str, str]], bool]:
    studies_dir = store / "studies"
    queue_dir = store / "_queue"
    candidates = state.phases.get("find")
    candidate_count = candidates.counts.get("studies", 0) if candidates else 0
    accepted_count = _count_json(studies_dir)
    claim_paths = active_claim_paths(store)
    claims = []
    claim_read_errors = 0
    for path in claim_paths:
        try:
            claims.append(read_node(path))
        except (OSError, ValueError):
            claim_read_errors += 1

    review_candidates = []
    for path in human_review_candidate_paths(store):
        try:
            review_candidates.append(read_node(path))
        except (OSError, ValueError):
            claim_read_errors += 1
    decisions = load_recorded_decisions(store, store.name)
    review_assessments = classify_claims(
        claims, recorded_decisions=decisions,
        collision_reference_claims=review_candidates)
    review_counts = workload_counts(review_assessments.values(), raw_only=True)
    candidate_assessments = classify_claims(
        review_candidates, recorded_decisions=decisions,
        collision_reference_claims=review_candidates)
    candidate_counts = workload_counts(candidate_assessments.values(), raw_only=True)
    studies_with_claims = len({claim.study_id for claim in claims})
    extraction = state.phases.get("extract")
    needs_fulltext = extraction.counts.get("needs_fulltext", 0) if extraction else 0
    queue_count = _count_json(queue_dir)
    evidence = {
        "candidates": candidate_count or accepted_count,
        "candidate_label": ("Studies found" if candidate_count else
                            "Studies in imported checkpoint" if imported else "Studies in project"),
        "accepted": accepted_count,
        "claims": len(claim_paths),
        "studies_with_claims": studies_with_claims,
        "human_review_required": candidate_counts[HUMAN_REQUIRED],
        "remediation_required": review_counts[REMEDIATION_REQUIRED],
        "normalization_governance": review_counts[NORMALIZATION_GOVERNANCE],
    }
    attention = []
    if queue_count:
        attention.append({
            "count": queue_count,
            "title": "Citations need a source decision",
            "description": "These studies could not be verified and are waiting in the citation queue. This is not a relevance rejection.",
            "href": f"/store/{store.name}/find",
        })
    if needs_fulltext:
        attention.append({
            "count": needs_fulltext,
            "title": "Full text needed",
            "description": "These studies need a usable full-text source before claims can be extracted.",
            "href": f"/store/{store.name}/extract",
        })
    if candidate_counts[HUMAN_REQUIRED]:
        attention.append({
            "count": candidate_counts[HUMAN_REQUIRED],
            "title": "Claims need human review",
            "description": "Resolve source conflicts, uncertain protocol relevance, and any unresolved estimate identities.",
            "href": f"/store/{store.name}/extract?status=human_review#review",
        })
    if review_counts[REMEDIATION_REQUIRED]:
        attention.append({
            "count": review_counts[REMEDIATION_REQUIRED],
            "title": "Claims need pipeline remediation",
            "description": "Retry source acquisition or extraction and complete missing claim content through the pipeline.",
            "href": f"/store/{store.name}/extract",
        })
    if review_counts[NORMALIZATION_GOVERNANCE]:
        attention.append({
            "count": review_counts[NORMALIZATION_GOVERNANCE],
            "title": "Normalization decisions pending",
            "description": "Review proposed terminology mappings through the normalization vocabulary workflow.",
            "href": f"/store/{store.name}/vocabulary",
        })
    if claim_read_errors:
        attention.append({
            "count": claim_read_errors,
            "title": "Claims could not be read",
            "description": "Some stored claim files could not be parsed. Check the project files before continuing synthesis.",
            "href": f"/store/{store.name}/extract#review",
        })
    return evidence, attention, bool(candidate_count or accepted_count or claim_paths)


def _phase_groups(state, slug: str, dashboard_exists: bool,
                  imported: dict | None = None, evidence: dict | None = None,
                  *, store: Path | None = None, facts: dict | None = None) -> list[dict]:
    phase_labels = {
        "find": ("Search sources", "find"),
        "digest": ("Prepare search records", "find"),
        "judge": ("Relevance screening", "find"),
        "gate": ("Citation verification", "find"),
        "extract": ("Full-text extraction", "extract"),
        "review": ("Human review decisions", "extract?status=human_review#review"),
        "normalize": ("Normalize terminology", "normalize"),
        "aggregate": ("Organize canonical questions", "canonicalize"),
        "mismatch": ("Compare questions and evidence", "canonicalize#compare"),
        "fidelity": ("Headline-to-evidence check", "extract#fidelity"),
    }
    group_specs = (
        ("Define the question", ("protocol",)),
        ("Find & screen studies", ("find", "digest", "judge", "gate")),
        ("Extract & review evidence", ("extract", "review", "fidelity")),
        ("Normalize terms", ("normalize",)),
        ("Review vocabulary", ("vocabulary",)),
        ("Organize questions", ("aggregate",)),
        ("Compare evidence", ("mismatch",)),
        ("Evidence Dashboard", ("dashboard",)),
    )

    def phase_row(name: str) -> dict[str, str]:
        if name == "protocol":
            return {
                "name": "protocol",
                "label": "Research protocol",
                "status": "done" if state.protocol else "pending",
                "counts": f"version {state.protocol.version}" if state.protocol else "—",
                "last_run": "—",
                "href": f"/store/{slug}/protocol",
            }
        if name == "dashboard":
            return {
                "name": "dashboard",
                "label": "Evidence dashboard",
                "status": "done" if dashboard_exists else "pending",
                "counts": "1 dashboard" if dashboard_exists else "—",
                "last_run": "—",
                "href": f"/store/{slug}/dashboard",
            }
        if name == "vocabulary":
            normalize = state.phases.get("normalize")
            normalize_complete = bool(
                normalize and (
                    normalize.status == PhaseStatus.done
                    or normalize.counts.get("technical_complete")))
            pending = int((evidence or {}).get("normalization_governance") or 0)
            status = ("done" if normalize_complete and not pending else
                      "blocked" if normalize_complete else "pending")
            return {
                "name": "vocabulary",
                "label": "Terminology governance",
                "status": status,
                "status_label": status,
                "counts": f"{pending} pending decisions" if pending else "—",
                "last_run": "—",
                "href": f"/store/{slug}/vocabulary",
            }

        phase = (effective_phase(state, store, name, facts)
                 if store is not None else state.phases.get(name))
        if phase is None:
            default_status = PhaseStatus.blocked if name == "extract" else PhaseStatus.pending
            phase = PhaseState(status=default_status)
        label, page = phase_labels[name]
        row = {
            "name": name,
            "label": label,
            "status": phase.status.value,
            "status_label": phase.status.value,
            "counts": ", ".join(f"{key}: {value}" for key, value in phase.counts.items()) or "—",
            "last_run": phase.last_run or "—",
            "href": f"/store/{slug}/{page}",
        }
        if imported:
            source_phase = imported.get("source_phase")
            source_version = imported.get("source_version")
            source = f"{source_phase}/v{source_version}" if source_version else str(source_phase)
            if name in {"find", "digest", "judge", "gate"} and source_phase in {"extract", "normalize", "aggregate", "mismatch", "fidelity", "dashboard"}:
                row.update(status="done", status_label="imported", last_run=f"source {source}")
                if name == "find":
                    row["counts"] = f"accepted study artifacts: {(evidence or {}).get('accepted', 0)}"
                else:
                    row["counts"] = "included in source checkpoint; detailed source metrics unavailable"
            if name == "extract" and source_phase in {"extract", "normalize", "aggregate", "mismatch", "fidelity", "dashboard"}:
                row.update(
                    status="done", status_label="imported", last_run=f"source {source}",
                    counts=(f"accepted studies: {(evidence or {}).get('accepted', 0)}, "
                            f"studies with claims: {(evidence or {}).get('studies_with_claims', 0)}, "
                            f"claims: {(evidence or {}).get('claims', 0)}"),
                )
            if (name == "normalize" and source_phase == "normalize"
                    and imported.get("imported_active") and imported.get("technical_complete")):
                counts = imported.get("counts") or {}
                row.update(
                    status="blocked" if not imported.get("completion_gate_passed") else "done",
                    status_label="needs review" if not imported.get("completion_gate_passed") else "complete",
                    last_run=f"source {source}",
                    counts=(f"claims coded: {counts.get('claims_coded', '—')}, "
                            f"fields coded: {counts.get('fields_coded', '—')}, "
                            f"proposed mappings: {counts.get('proposed_new', '—')}"),
                )
        return row

    groups = [
        {"label": label, "phases": [phase_row(name) for name in names]}
        for label, names in group_specs
    ]
    known = {name for _, names in group_specs for name in names}
    extra_names = [name for name in state.phases if name not in known and name not in PHASES]
    if extra_names:
        groups.append({
            "label": "Other recorded phases",
            "phases": [
                {
                    "name": name,
                    "label": name.replace("_", " ").title(),
                    "status": phase.status.value,
                    "counts": ", ".join(f"{key}: {value}" for key, value in phase.counts.items()) or "—",
                    "last_run": phase.last_run or "—",
                    "href": "",
                }
                for name in extra_names
                if (phase := state.phases[name])
            ],
        })
    return groups


@router.get("/store/{slug}")
def overview(request: Request, slug: str, checkpoint_imported: bool = False):
    store = store_dir(request, slug)
    state = load_state(store)
    imported = imported_checkpoint_context(state)
    resume_stage = imported_resume_stage(state)
    dashboard_path = store / "dashboard.html"
    review_paths = sorted(store.glob("review-*.html"))
    facts = materialized_facts(store)
    recorded_downstream_done = any(
        state.phases.get(name) and state.phases[name].status == PhaseStatus.done
        for name in ("aggregate", "mismatch", "fidelity")) or bool(facts.get("dashboard"))
    if resume_stage in {"normalize", "normalize_review"} and recorded_downstream_done:
        resume_stage = None
    resume_phase = {
        "find": "find", "extract": "extract", "normalize": "normalize",
        "normalize_review": "normalize", "canonicalize": "aggregate",
        "aggregate": "aggregate", "mismatch": "mismatch", "fidelity": "fidelity",
    }.get(resume_stage or "")
    if (resume_stage not in {"normalize", "normalize_review"} and resume_phase
            and _phase_status(state, resume_phase, store, facts) == "done"):
        resume_stage = None
    evidence, attention, has_evidence = _evidence_snapshot(store, state, imported=bool(imported))
    dashboard_current = dashboard_path.exists() and (not state.protocol_changed_at or
                        state.dashboard_protocol_version == state.protocol.version)
    workflow = _workflow(
        state, dashboard_current, resume_stage,
        human_review_required=evidence.get("human_review_required", 0),
        normalization_governance=evidence.get("normalization_governance", 0),
        store=store, facts=facts)
    return request.app.state.templates.TemplateResponse(request, "store_overview.html", {
        "slug": slug, "project_name": state.project_name, "active": "overview",
        "next_step": _next_step(
            state, slug, dashboard_current, resume_stage,
            normalization_governance=evidence.get("normalization_governance", 0),
            store=store, facts=facts),
        "protocol": state.protocol,
        "workflow": workflow,
        "phase_groups": _phase_groups(
            state, slug, dashboard_current, imported, evidence, store=store, facts=facts),
        "imported_context": imported,
        "evidence": evidence,
        "attention": attention,
        "has_evidence": has_evidence,
        "has_dashboard": dashboard_path.exists(),
        "review_html": review_paths[0].name if review_paths else None,
        "checkpoint_count": len(state.checkpoints),
        "checkpoint_imported": checkpoint_imported,
    })


@router.get("/store/{slug}/files/{filename}")
def serve_generated_file(request: Request, slug: str, filename: str):
    """Serve dashboard.html / review-<slug>.html straight from the store --
    both are pre-existing self-contained artifacts, not Jinja templates."""
    store = store_dir(request, slug)
    if "/" in filename or "\\" in filename or filename not in (
            "dashboard.html", *(p.name for p in store.glob("review-*.html"))):
        raise HTTPException(404, "no such file")
    path = store / filename
    if not path.is_file():
        raise HTTPException(404, "no such file")
    state = load_state(store)
    if state.protocol_changed_at and (
            (filename == "dashboard.html" and state.dashboard_protocol_version != state.protocol.version)
            or (filename.startswith("review-") and any(
                state.phases.get(name) and state.phases[name].status != PhaseStatus.done
                for name in ("find", "extract")))):
        notice = ('<aside role="status" style="padding:16px;background:#fff2cc;color:#5b4100">'
                  'Historical results: the research protocol has changed. '
                  'Re-run the workflow before treating this evidence as current.</aside>')
        html = path.read_text(encoding="utf-8")
        if "<body>" in html:
            html = html.replace("<body>", "<body>" + notice, 1)
        else:
            html = notice + html
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})
    return FileResponse(path, headers={"Cache-Control": "no-cache"})


@router.get("/store/{slug}/api/claims-view")
def claims_view(request: Request, slug: str,
                granularity: str = "contrast_specific"):
    """Read-only API for the user-selected Claim view; storage never changes."""
    if granularity not in {"contrast_specific", "outcome_population"}:
        raise HTTPException(422, "invalid granularity")
    from living_evidence.tools.claims.hierarchy import view_projection
    from living_evidence.tools.schema.mdio import read_node
    store = store_dir(request, slug)
    claims = [read_node(path) for path in active_claim_paths(store)]
    return {"granularity": granularity, "scientific_storage_mutated": False,
            "items": view_projection(claims, granularity)}
