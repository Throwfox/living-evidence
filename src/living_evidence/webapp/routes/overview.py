"""Store overview -- the web equivalent of `LE status`."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse

from living_evidence.tools.review.workload import (
    HUMAN_REQUIRED,
    NORMALIZATION_GOVERNANCE,
    REMEDIATION_REQUIRED,
    classify_claims,
    load_recorded_decisions,
    workload_counts,
)
from living_evidence.tools.schema.mdio import read_node
from living_evidence.tools.state.io import load_state, state_path
from living_evidence.tools.state.ledger import PHASES, PhaseState, PhaseStatus
from living_evidence.tools.state.resume import imported_checkpoint_context, imported_resume_stage

router = APIRouter()


def store_dir(request: Request, slug: str) -> Path:
    store = request.app.state.stores_root / slug
    if not state_path(store).exists():
        raise HTTPException(404, f"no store named {slug!r}")
    return store


def _phase_status(state, name: str) -> str:
    phase = state.phases.get(name)
    return phase.status.value if phase else "pending"


def _workflow(state, has_dashboard: bool, resume_stage: str | None = None,
              human_review_required: int = 0) -> list[dict[str, str]]:
    protocol_ready = state.protocol is not None
    resume_order = {
        "find": 1, "extract": 2, "normalize": 3, "normalize_review": 3, "canonicalize": 4,
        "aggregate": 4, "mismatch": 5, "fidelity": 6, "dashboard": 7,
    }.get(resume_stage or "", 0)
    find_done = _phase_status(state, "find") == "done" or resume_order >= 2
    extract_done = _phase_status(state, "extract") == "done" or resume_order >= 3
    synthesis_phases = ("normalize", "aggregate", "mismatch")
    synthesis_done = all(_phase_status(state, phase) == "done" for phase in synthesis_phases)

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

    review_done = _phase_status(state, "review") == "done"
    if review_done:
        review_status, review_detail = "complete", "Review decisions imported"
    elif extract_done and human_review_required:
        review_status = "current"
        review_detail = f"Resolve {human_review_required} claims requiring scientific judgment"
    elif extract_done:
        review_status, review_detail = "optional", "No unresolved human-review decisions"
    else:
        review_status, review_detail = "upcoming", "Available after claims are extracted"

    if synthesis_done:
        synthesis_status, synthesis_detail = "complete", "Terms normalized; questions organized and compared"
    elif resume_stage == "normalize_review":
        synthesis_status, synthesis_detail = "current", "Normalization ran; review its completion gate before organizing evidence"
    elif extract_done:
        synthesis_status, synthesis_detail = "current", "Normalize terms, organize questions, and compare evidence"
    else:
        synthesis_status, synthesis_detail = "upcoming", "Starts after claim extraction"

    if _phase_status(state, "fidelity") == "done":
        fidelity_status, fidelity_detail = "complete", "Headline-to-evidence check recorded"
    elif extract_done:
        fidelity_status, fidelity_detail = "current", "Check study headlines against extracted evidence"
    else:
        fidelity_status, fidelity_detail = "upcoming", "Available after evidence extraction"

    if has_dashboard:
        explore_status, explore_detail = "complete", "Evidence dashboard is ready"
    elif synthesis_done:
        explore_status, explore_detail = "current", "Build the dashboard to explore results"
    else:
        explore_status, explore_detail = "upcoming", "Available as synthesis results are prepared"

    return [
        {"label": "Define the question", "status": protocol_status, "detail": protocol_detail,
         "href": "protocol"},
        {"label": "Find & screen studies", "status": find_status, "detail": find_detail,
         "href": "find"},
        {"label": "Extract evidence", "status": extract_status, "detail": extract_detail,
         "href": "extract"},
        {"label": "Review claims", "status": review_status, "detail": review_detail,
         "href": "review"},
        {"label": "Synthesize evidence", "status": synthesis_status, "detail": synthesis_detail,
         "href": "normalize"},
        {"label": "Check evidence fidelity", "status": fidelity_status, "detail": fidelity_detail,
         "href": "fidelity"},
        {"label": "Explore results", "status": explore_status, "detail": explore_detail,
         "href": "dashboard"},
    ]


def _next_step(state, slug: str, has_dashboard: bool,
               resume_stage: str | None = None) -> dict[str, str | None]:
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
                     "Compare evidence", "mismatch"),
        "fidelity": ("Check headline-to-evidence fidelity", "Continue the imported project with the fidelity assessment.",
                     "Run fidelity check", "fidelity"),
        "dashboard": ("Explore your evidence synthesis", "Build the dashboard for the imported project.",
                      "Build dashboard", "dashboard"),
    }
    if resume_stage in imported_steps:
        title, description, button, page = imported_steps[resume_stage]
        return {"title": title, "description": description, "button": button,
                "href": f"/store/{slug}/{page}"}
    if _phase_status(state, "find") != "done":
        return {
            "title": "Find and screen studies",
            "description": "Run the search from your protocol. Relevance screening and citation verification are handled as separate checks.",
            "button": "Find studies",
            "href": f"/store/{slug}/find",
        }
    if _phase_status(state, "extract") != "done":
        return {
            "title": "Extract claims from full text",
            "description": "Claims are extracted from usable full-text sources; studies without full text remain visible for follow-up.",
            "button": "Review studies & extract",
            "href": f"/store/{slug}/extract",
        }
    for phase, title, description, button, page in (
        ("normalize", "Normalize study terminology",
         "Map extracted terms to the project vocabularies while retaining the original labels.",
         "Normalize claims", "normalize"),
        ("aggregate", "Organize claims into research questions",
         "Group compatible evidence without collapsing distinct estimates.",
         "Organize evidence", "canonicalize"),
        ("mismatch", "Compare evidence across studies",
         "Explore how closely the studies address comparable research questions.",
         "Compare evidence", "mismatch"),
        ("fidelity", "Check headline-to-evidence fidelity",
         "Review whether study conclusions are supported by their reported results.",
         "Run fidelity check", "fidelity"),
    ):
        if _phase_status(state, phase) != "done":
            return {
                "title": title,
                "description": description,
                "button": button,
                "href": f"/store/{slug}/{page}",
            }
    if not has_dashboard:
        return {
            "title": "Explore your evidence synthesis",
            "description": "Build a dashboard to review the organized evidence and study comparisons.",
            "button": "Build dashboard",
            "href": f"/store/{slug}/dashboard",
        }
    return {
        "title": "Your evidence dashboard is ready",
        "description": "Open the dashboard to explore the current synthesis. You can continue updating this project as new evidence becomes available.",
        "button": "Open dashboard",
        "href": f"/store/{slug}/files/dashboard.html",
    }


def _count_json(directory: Path) -> int:
    return sum(1 for path in directory.glob("*.json") if path.is_file())


def _evidence_snapshot(store: Path, state, *, imported: bool = False) -> tuple[dict, list[dict[str, str]], bool]:
    studies_dir = store / "studies"
    queue_dir = store / "_queue"
    claims_dir = store / "claims"
    candidates = state.phases.get("find")
    candidate_count = candidates.counts.get("studies", 0) if candidates else 0
    accepted_count = _count_json(studies_dir)
    claim_paths = sorted(claims_dir.glob("c_*.json")) if claims_dir.is_dir() else []
    claims = []
    claim_read_errors = 0
    for path in claim_paths:
        try:
            claims.append(read_node(path))
        except (OSError, ValueError):
            claim_read_errors += 1

    review_assessments = classify_claims(
        claims, recorded_decisions=load_recorded_decisions(store, store.name))
    review_counts = workload_counts(review_assessments.values(), raw_only=True)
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
        "human_review_required": review_counts[HUMAN_REQUIRED],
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
    if review_counts[HUMAN_REQUIRED]:
        attention.append({
            "count": review_counts[HUMAN_REQUIRED],
            "title": "Claims need human review",
            "description": "Resolve source conflicts, uncertain protocol relevance, and any unresolved estimate identities.",
            "href": f"/store/{store.name}/review",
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
            "href": f"/store/{store.name}/normalize?status=governance",
        })
    if claim_read_errors:
        attention.append({
            "count": claim_read_errors,
            "title": "Claims could not be read",
            "description": "Some stored claim files could not be parsed. Check the project files before continuing synthesis.",
            "href": f"/store/{store.name}/review",
        })
    return evidence, attention, bool(candidate_count or accepted_count or claim_paths)


def _phase_groups(state, slug: str, dashboard_exists: bool,
                  imported: dict | None = None, evidence: dict | None = None) -> list[dict]:
    phase_labels = {
        "find": ("Search sources", "find"),
        "digest": ("Prepare search records", "find"),
        "judge": ("Relevance screening", "find"),
        "gate": ("Citation verification", "find"),
        "extract": ("Full-text extraction", "extract"),
        "review": ("Human review decisions", "review"),
        "normalize": ("Normalize terminology", "normalize"),
        "aggregate": ("Organize canonical questions", "canonicalize"),
        "mismatch": ("Compare questions and evidence", "mismatch"),
        "fidelity": ("Headline-to-evidence check", "fidelity"),
    }
    group_specs = (
        ("Define the question", ("protocol",)),
        ("Find & screen studies", ("find", "digest", "judge", "gate")),
        ("Extract evidence", ("extract",)),
        ("Review claims", ("review",)),
        ("Synthesize evidence", ("normalize", "aggregate", "mismatch")),
        ("Check evidence fidelity", ("fidelity",)),
        ("Explore results", ("dashboard",)),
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

        phase = state.phases.get(name)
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
    evidence, attention, has_evidence = _evidence_snapshot(store, state, imported=bool(imported))
    dashboard_current = dashboard_path.exists() and (not state.protocol_changed_at or
                        state.dashboard_protocol_version == state.protocol.version)
    workflow = _workflow(
        state, dashboard_current, resume_stage,
        human_review_required=evidence.get("human_review_required", 0))
    return request.app.state.templates.TemplateResponse(request, "store_overview.html", {
        "slug": slug, "project_name": state.project_name, "active": "overview",
        "next_step": _next_step(state, slug, dashboard_current, resume_stage),
        "protocol": state.protocol,
        "workflow": workflow,
        "phase_groups": _phase_groups(state, slug, dashboard_current, imported, evidence),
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
    claims = [read_node(path) for path in sorted((store / "claims").glob("c_*.json"))]
    return {"granularity": granularity, "scientific_storage_mutated": False,
            "items": view_projection(claims, granularity)}
