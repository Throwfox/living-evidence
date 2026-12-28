"""Store picker + creation -- the web equivalent of `LE init`."""
from __future__ import annotations

import re
import shutil
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse

from living_evidence.tools.state.io import load_state, save_state, state_path
from living_evidence.tools.state.ledger import new_state
from living_evidence.tools.state.materialized import effective_phase, materialized_facts
from living_evidence.tools.state.resume import imported_resume_stage
from living_evidence.webapp.first_look import page_or_checking

router = APIRouter()


def stores_root(request: Request) -> Path:
    root = request.app.state.stores_root
    root.mkdir(parents=True, exist_ok=True)
    return root


def _slug_base(project_name: str) -> str:
    normalized = unicodedata.normalize("NFKC", project_name).strip().lower()
    slug = re.sub(r"[^\w]+", "-", normalized, flags=re.UNICODE).strip("-_")
    return slug or "research-project"


def _project_status(state, store: Path | None = None) -> str:
    if state is None or state.protocol is None:
        return "Protocol not set up"
    facts = materialized_facts(store) if store is not None else None
    resume = imported_resume_stage(state)
    resume_phase = {"find": "find", "extract": "extract", "fidelity": "fidelity",
                    "code": "normalize", "synthesize": "aggregate"}.get(resume or "")
    if resume_phase and store is not None and effective_phase(
            state, store, resume_phase, facts).status.value == "done":
        resume = None
    if resume:
        from living_evidence.webapp.pipeline import run_title
        return f"Next: {run_title(resume)}"
    phase_status = {
        name: effective_phase(state, store, name, facts).status.value
        if store is not None else phase.status.value
        for name, phase in state.phases.items()
    }
    if phase_status.get("find") != "done":
        return "Next: Find studies"
    if phase_status.get("extract") != "done":
        return "Next: Extract claims"
    normalize_phase = (effective_phase(state, store, "normalize", facts)
                       if store is not None else state.phases.get("normalize"))
    normalize_complete = bool(
        normalize_phase
        and (
            normalize_phase.status.value == "done"
            or normalize_phase.counts.get("technical_complete")
        )
    )
    if not normalize_complete:
        return "Next: Normalize claims"
    if phase_status.get("aggregate") != "done":
        return "Next: Organize evidence"
    if phase_status.get("mismatch") != "done":
        return "Next: Compare evidence"
    if (not facts or not facts.get("dashboard")) and state.dashboard_protocol_version != state.protocol.version:
        return "Next: Open the Evidence Dashboard"
    return "Synthesis complete"


def _pipeline_status(state, store: Path) -> str:
    """The project's next step on the current pipeline, and what it has spent."""
    if state is None:
        return "No ledger"
    if state.protocol is None:
        return "Protocol not set up"
    from living_evidence.tools.cost.session import total_spent
    from living_evidence.webapp import pipeline
    next_key = pipeline.next_step(store, state, pipeline.project_statuses(store))
    step = pipeline.STEP_BY_KEY.get(next_key) if next_key else None
    text = f"Next: {step.title}" if step else "Up to date"
    spent = total_spent(state)
    if state.budget_usd is not None:
        text += f" · ${spent:.2f} of ${state.budget_usd:.2f} spent"
    elif spent:
        text += f" · ${spent:.2f} spent"
    return text


def _projects(root: Path) -> list[dict]:
    projects = []
    for directory in sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.name):
        state_file = state_path(directory)
        state = load_state(directory) if state_file.exists() else None
        projects.append({
            "slug": directory.name,
            "name": state.project_name if state and state.project_name else directory.name,
            "status": _pipeline_status(state, directory),
            "demo_mode": bool(state and state.demo_mode),
            "demo_kind": state.demo_kind if state else None,
        })
    name_counts: dict[str, int] = {}
    for project in projects:
        identity = _slug_base(project["name"])
        name_counts[identity] = name_counts.get(identity, 0) + 1
    for project in projects:
        project["name_conflict"] = name_counts[_slug_base(project["name"])] > 1
    return projects


@router.get("/")
def home(request: Request, deleted: str | None = None):
    if request.app.state.read_only:          # visitors come for the project, not the library
        found = [p for p in stores_root(request).iterdir() if state_path(p).exists()]
        if len(found) == 1:
            return RedirectResponse(f"/store/{found[0].name}", status_code=307)

    def frame():
        found = [p for p in sorted(stores_root(request).iterdir()) if p.is_dir()]
        return {"title": "Living Evidence Synthesis", "text": "Your projects.", "rows": [
            {"href": f"/store/{p.name}", "name": _name(p)} for p in found]}
    return page_or_checking(request, lambda: _home_page(request, deleted), frame)


def _name(store: Path) -> str:
    state = load_state(store) if state_path(store).exists() else None
    return state.project_name if state and state.project_name else store.name


def _home_page(request: Request, deleted: str | None):
    root = stores_root(request)
    from living_evidence.tools.state.bundle import list_bundle_paths
    from living_evidence.tools.demo import find_replay_source
    bundles = list_bundle_paths(request.app.state.bundles_root)
    replay_source = None if request.app.state.read_only else find_replay_source(root)
    return request.app.state.templates.TemplateResponse(
        request, "home.html", {
            "projects": _projects(root), "deleted_project": deleted,
            "bundle_count": len(bundles),
            "demo_source": replay_source,
        })


@router.post("/stores")
def create_store(request: Request, slug: str | None = Form(None), query: str = Form(""),
                 project_name: str | None = Form(None)):
    root = stores_root(request)
    entered_name = slug if slug is not None else project_name
    if entered_name is None:
        raise HTTPException(422, "project name is required")
    project_name = entered_name.strip()
    if not project_name:
        raise HTTPException(422, "project name must not be blank")

    slug = _slug_base(project_name)
    store = root / slug
    conflicts = [
        project for project in _projects(root)
        if _slug_base(project["name"]) == slug or _slug_base(project["slug"]) == slug
    ]
    if conflicts:
        exact_name_exists = any(project["name"].casefold() == project_name.casefold()
                                for project in conflicts)
        if exact_name_exists:
            error = "A project with this name already exists. Open an existing project instead."
        else:
            error = ("This name matches an existing project's address. "
                     "Choose a more specific project name.")
        return request.app.state.templates.TemplateResponse(
            request, "home.html", {
                "projects": _projects(root),
                "create_error": error,
                "conflicting_projects": conflicts,
                "form_project_name": project_name,
                "form_query": query,
            }, status_code=409)

    if not state_path(store).exists():
        now = datetime.now(timezone.utc).isoformat()
        save_state(new_state(str(store), now=now, query=query.strip() or None,
                             project_name=project_name), store)
    return RedirectResponse(f"/store/{slug}", status_code=303)


@router.post("/demo")
def create_full_demo(request: Request):
    """Create a protocol-only guided replay of one frozen real project."""
    from living_evidence.tools.demo import create_replay_store, find_replay_source

    root = stores_root(request)
    source = find_replay_source(root)
    if source is None:
        raise HTTPException(409, "No completed real project is available for demo replay.")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    slug = f"living-evidence-replay-{stamp}-{uuid.uuid4().hex[:4]}"
    project_name = f"Living Evidence Replay Demo · {stamp}"
    create_replay_store(
        source["snapshot"],
        root / slug,
        project_name=project_name,
        now=datetime.now(timezone.utc).isoformat(),
        source_project=source["project_name"],
        source_checkpoint=source["checkpoint"],
    )
    return RedirectResponse(f"/store/{slug}?demo_created=1", status_code=303)


@router.post("/stores/{slug}/delete")
def delete_store(request: Request, slug: str, confirm_name: str = Form(...)):
    root = stores_root(request).resolve()
    store = root / slug
    if store.is_symlink() or store.resolve().parent != root or not store.is_dir():
        raise HTTPException(404, "no such project")
    if not state_path(store).is_file():
        raise HTTPException(404, "no such project")

    state = load_state(store)
    project_name = state.project_name or store.name
    if confirm_name != project_name:
        raise HTTPException(400, "project name confirmation did not match; nothing was deleted")

    shutil.rmtree(store)
    return RedirectResponse(f"/?deleted={quote(project_name)}", status_code=303)
