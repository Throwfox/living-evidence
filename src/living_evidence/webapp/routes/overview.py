"""Store overview -- the web equivalent of `LE status`."""
from __future__ import annotations

import json
import re
from pathlib import Path

from living_evidence.tools.claims.curation import active_claim_paths

from fastapi import APIRouter, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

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
from living_evidence.webapp.first_look import page_or_checking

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
    elif extract_done and review_done:
        extract_status, extract_detail = "complete", "Extraction and required claim review are complete; the completeness check runs with extraction"

    if normalize_complete:
        normalize_status, normalize_detail = "complete", "Terminology normalization run is available"
    elif extract_done:
        normalize_status, normalize_detail = "current", "Normalize extracted terminology"
    else:
        normalize_status, normalize_detail = "upcoming", "Available after claim extraction"

    aggregate_done = _phase_status(state, "aggregate", store, facts) == "done"
    if aggregate_done:
        organize_status, organize_detail = "complete", "Canonical Questions organized"
    elif normalize_complete:
        organize_status, organize_detail = "current", "Organize normalized claims into Canonical Questions"
    else:
        organize_status, organize_detail = "upcoming", "Available after normalization"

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
        explore_status, explore_detail = "upcoming", "Available after studies are compared"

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
            "description": "Write down your research question and scope. The search and the screening follow them.",
            "button": "Set up protocol",
            "href": f"/store/{slug}/protocol",
        }
    imported_steps = {
        "find": ("Find and screen studies", "The imported project goes on at the search and screening.",
                 "Find studies", "find"),
        "extract": ("Extract claims from full text", "The imported project goes on at extraction.",
                    "Review studies & extract", "extract"),
        "normalize": ("Normalize study terminology", "The imported project goes on at terminology normalization. Complete its recorded gate.",
                      "Normalize claims", "normalize"),
        "normalize_review": ("Review normalization results", "The normalization run is technically complete. Check what its completion gate found, and the normalized claims.",
                             "Review results", "normalize"),
        "canonicalize": ("Organize claims into research questions", "The imported project goes on with organizing the normalized claims.",
                         "Organize evidence", "canonicalize"),
        "aggregate": ("Organize claims into research questions", "The imported project goes on with organizing the normalized claims.",
                      "Organize evidence", "canonicalize"),
        "mismatch": ("Compare evidence across studies", "The imported project goes on with comparing questions and evidence.",
                     "Compare evidence", "canonicalize#compare"),
        "fidelity": ("Check that no result of the abstracts is missing", "The imported project goes on with the completeness check.",
                     "Run the completeness check", "extract#fidelity"),
        "dashboard": ("Build the dashboard", "It is the last step of the imported project.",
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
            "description": "Run the search from your protocol. Relevance screening and citation verification are separate checks.",
            "button": "Find studies",
            "href": f"/store/{slug}/find",
        }
    if _phase_status(state, "extract", store, facts) != "done":
        return {
            "title": "Extract claims from full text",
            "description": "Claims are extracted from studies with usable full text. Studies without it stay in the list.",
            "button": "Review studies & extract",
            "href": f"/store/{slug}/extract",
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
            "description": "Match extracted terms to the project vocabularies. The original labels are kept.",
            "button": "Normalize claims",
            "href": f"/store/{slug}/normalize",
        }
    for phase, title, description, button, page in (
        ("aggregate", "Organize claims into research questions",
         "Group claims whose evidence is compatible. Distinct estimates stay separate.",
         "Organize evidence", "canonicalize"),
        ("mismatch", "Compare evidence across studies",
         "See how close the research questions of the studies are to each other.",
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
            "title": "Build the evidence view",
            "description": "It shows the questions and the comparisons.",
            "button": "Build evidence view",
            "href": f"/store/{slug}/dashboard",
        }
    return {
        "title": "Your evidence view is ready",
        "description": "Open it to see the current synthesis.",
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
            "description": "Decide on source conflicts, uncertain relevance to the protocol, and estimates whose identity is unresolved.",
            "href": f"/store/{store.name}/extract?status=human_review#review",
        })
    if review_counts[REMEDIATION_REQUIRED]:
        attention.append({
            "count": review_counts[REMEDIATION_REQUIRED],
            "title": "Claims need a technical repair",
            "description": "Fetch the full text or run extraction again to fill in what these claims are missing.",
            "href": f"/store/{store.name}/extract",
        })
    if review_counts[NORMALIZATION_GOVERNANCE]:
        attention.append({
            "count": review_counts[NORMALIZATION_GOVERNANCE],
            "title": "Normalization decisions pending",
            "description": "Check the proposed term mappings on the vocabulary page.",
            "href": f"/store/{store.name}/vocabulary",
        })
    if claim_read_errors:
        attention.append({
            "count": claim_read_errors,
            "title": "Claims could not be read",
            "description": "Some stored claim files could not be parsed. Check the project files before you go on.",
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
        "fidelity": ("Completeness check", "extract#fidelity"),
    }
    group_specs = (
        ("Define the question", ("protocol",)),
        ("Find & screen studies", ("find", "digest", "judge", "gate")),
        ("Extract & review evidence", ("extract", "review", "fidelity")),
        ("Normalize terms", ("normalize",)),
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


SHIPPED_PROFILES = ("diabetes-drugs-cancer", "diabetes-drugs-fracture")


def _spend_rows(spend: dict) -> list[tuple[str, float]]:
    """Spend by step, named as the pipeline names its steps and in its order;
    anything else (an older stage's spend) after them, by name."""
    from living_evidence.webapp.pipeline import CHECK, REFRESH, STEPS
    order = [key for step in STEPS for key in ((step.key, CHECK.key) if step.key == "extract" else (step.key,))]
    order.append(REFRESH.key)
    titles = {step.key: step.title for step in (*STEPS, CHECK, REFRESH)}
    known = [(titles[key], spend[key]) for key in order if key in spend]
    return known + sorted((key, amount) for key, amount in spend.items() if key not in titles)


def _profile_choice(request: Request, state) -> tuple[str, str]:
    """(the profile this project uses, a line describing it)."""
    from living_evidence.tools.synthesis.profile import load_profile
    cfg_path = request.app.state.config_path
    cfg = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.exists() else {}
    name = state.synthesis_profile or (cfg.get("synthesis") or {}).get("profile") or SHIPPED_PROFILES[0]
    try:
        profile = load_profile(name)
        title = profile.title or profile.name
    except (OSError, ValueError) as exc:
        return name, ("A profile of this project's own" if request.app.state.read_only else f"{name} (cannot be read: {exc})")
    source = "uploaded file " + Path(name).name if Path(name).suffix else "shipped"
    origin = "" if state.synthesis_profile else " (the default)"
    return name, f"{title}{origin}: {profile.name}, {source}."


@router.get("/store/{slug}")
def overview(request: Request, slug: str, notice: str | None = None):
    from living_evidence.webapp import pipeline
    store = store_dir(request, slug)

    def frame():
        state = load_state(store)
        return {"slug": slug, "active": "overview", "project_name": state.project_name,
                "title": state.project_name or slug,
                "text": state.protocol.research_question if state.protocol else "",
                "rows": [{"name": step.title, "href": f"/store/{slug}/" + (
                    "protocol" if step.key == "protocol" else f"step/{step.key}")} for step in pipeline.STEPS]}
    return page_or_checking(request, lambda: _overview_page(request, slug, notice), frame)


def _overview_page(request: Request, slug: str, notice: str | None):
    from living_evidence.tools.cost.session import total_spent
    from living_evidence.tools.schema.steps import search_on_record
    from living_evidence.tools.synthesis.profile import load_profile
    from living_evidence.webapp import pipeline
    from living_evidence.webapp.routes.pipeline import run_status
    store = store_dir(request, slug)
    state = load_state(store)

    def href(key):
        return f"/store/{slug}/protocol" if key == "protocol" else f"/store/{slug}/step/{key}"

    statuses = pipeline.project_statuses(store)      # worked out once for the page
    steps = [{"key": step.key, "title": step.title.replace("&", "&amp;"), "paid": step.paid,
              "status": statuses[step.key], "href": href(step.key),
              "description": step.description} for step in pipeline.STEPS]
    next_key = pipeline.next_step(store, state, statuses)
    next_row = next((row for row in steps if row["key"] == next_key), None)
    from living_evidence.tools.extract.results import waiting_for_full_text
    from living_evidence.tools.step_names import OLDER_STEPS, saved_after
    from living_evidence.webapp.answers import answer
    imported = imported_checkpoint_context(state)
    source = (imported or {}).get("source_phase")
    imported_from = f"saved {saved_after(source).lower()}" if source and source not in OLDER_STEPS else None
    spent = total_spent(state)
    profile_name, profile_label = _profile_choice(request, state)
    return request.app.state.templates.TemplateResponse(request, "project.html", {
        "slug": slug, "project_name": state.project_name, "active": "overview",
        "notice": notice, "imported": imported, "imported_from": imported_from,
        "question": state.protocol.research_question if state.protocol else None,
        "steps": steps, "next": next_row, "search": search_on_record(store),
        "waiting": answer(store, "waiting for full text", lambda: waiting_for_full_text(store)),
        "synthesis_current": (None if statuses["synthesize"] in ("to run", "waiting")
                              else statuses["synthesize"] == "done"),
        "spent": spent, "budget": state.budget_usd,
        "remaining": (state.budget_usd - spent) if state.budget_usd is not None else None,
        "spend_rows": _spend_rows(state.spend_usd),
        "profile_name": profile_name, "profile_label": profile_label,
        "shipped_profiles": [(name, load_profile(name).title) for name in SHIPPED_PROFILES],
        "run": run_status(request, slug, store),
    })


def _to_project(slug: str, notice: str) -> RedirectResponse:
    from urllib.parse import quote
    return RedirectResponse(f"/store/{slug}?notice={quote(notice)}", status_code=303)


@router.post("/store/{slug}/budget")
def set_budget(request: Request, slug: str, budget_usd: str = Form("")):
    from living_evidence.tools.state.io import save_state
    store = store_dir(request, slug)
    state = load_state(store)
    text = budget_usd.strip().lstrip("$")
    if not text:
        state.budget_usd = None
        save_state(state, store)
        return _to_project(slug, "Budget removed: runs are not capped.")
    try:
        value = float(text)
    except ValueError:
        value = -1
    if value <= 0:
        return _to_project(slug, f"{budget_usd!r} is not a budget: enter an amount in US dollars.")
    state.budget_usd = round(value, 2)
    save_state(state, store)
    return _to_project(slug, f"Budget set to ${state.budget_usd:.2f}.")


@router.post("/store/{slug}/profile")
async def set_profile(request: Request, slug: str, profile: str = Form(...),
                      profile_file: UploadFile | None = None):
    from living_evidence.tools.state.io import save_state
    from living_evidence.tools.synthesis.profile import load_profile
    import os
    store = store_dir(request, slug)
    state = load_state(store)
    attached = profile_file is not None and bool(profile_file.filename)
    if not attached:          # a file, when one is chosen, wins over the list
        if profile in SHIPPED_PROFILES:
            state.synthesis_profile = profile
            save_state(state, store)
            return _to_project(slug, f"Grouping profile: {load_profile(profile).title}.")
        return _to_project(slug, "Choose a profile, or a profile file to upload.")
    raw = await profile_file.read()
    target = store / "profiles" / (Path(profile_file.filename).stem or "profile")
    target = target.with_suffix(".json")
    target.parent.mkdir(parents=True, exist_ok=True)
    # Checked under another name first, so a bad file never replaces one in use.
    trial = target.with_name(f"{target.stem}.checking.json")
    trial.write_bytes(raw)
    try:
        loaded = load_profile(trial)
    except (OSError, ValueError) as exc:
        trial.unlink(missing_ok=True)
        return _to_project(slug, f"The profile file could not be used: {exc}")
    os.replace(trial, target)
    state.synthesis_profile = str(target.resolve())
    save_state(state, store)
    return _to_project(slug, f"Grouping profile: {loaded.title or loaded.name} (from {target.name}).")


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
                  'Earlier results: the research protocol has changed. '
                  'Run the steps again before you rely on them.</aside>')
        html = path.read_text(encoding="utf-8")
        html, placed = re.subn(r"<body[^>]*>", lambda tag: tag.group(0) + notice, html, count=1)
        if not placed:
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
