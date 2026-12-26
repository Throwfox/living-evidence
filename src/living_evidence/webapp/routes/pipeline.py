"""Step pages: estimate, confirm, run in the background, follow progress, cancel."""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse

from living_evidence.tools.config import strip_placeholders
from living_evidence.tools.state.io import load_state, state_path
from living_evidence.webapp import pipeline
from living_evidence.webapp.jobs import BudgetUsedUp, JobBusy

router = APIRouter()


def _store(request: Request, slug: str) -> Path:
    store = request.app.state.stores_root / slug
    if not state_path(store).exists():
        raise HTTPException(404, f"no project named {slug!r}")
    return store


def _config(request: Request) -> dict:
    path = request.app.state.config_path
    if path.exists():
        return strip_placeholders(json.loads(path.read_text(encoding="utf-8")))
    return {}


def _step(key: str) -> pipeline.Step:
    step = pipeline.STEP_BY_KEY.get(key)
    if step is None or key == "protocol":
        raise HTTPException(404, f"no step named {key!r}")
    return step


def _back(slug: str, key: str, notice: str | None = None) -> RedirectResponse:
    target = f"/store/{slug}/step/{key}"
    if notice:
        target += "?notice=" + quote(notice)
    return RedirectResponse(target, status_code=303)


def _synthesis_lacks_sources(store: Path) -> bool:
    """True for a synthesis made before estimates carried their source (quote,
    section, PMID), so its dashboard cannot trace an estimate to its finding."""
    path = store / "synthesis" / "synthesis.json"
    try:
        estimates = json.loads(path.read_text(encoding="utf-8")).get("estimates") or {}
    except (OSError, ValueError):
        return False
    return bool(estimates) and not any("source_quote" in item for item in estimates.values())


def run_status(request: Request, slug: str, store: Path) -> dict:
    """What the run panel shows: the current or last run of this project."""
    job = request.app.state.jobs.get(slug)
    if job is None:
        return {"running": False, "done": False, "stage": None}
    frame = None
    try:
        frame = json.loads((store / ".progress.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    step = pipeline.STEP_BY_KEY.get(job.stage)
    spent = job.meter.spent_usd if job.meter is not None and not job.done else job.spent_usd
    return {
        "running": not job.done, "done": job.done, "stage": job.stage,
        "title": step.title if step else job.stage,
        "frame": frame, "elapsed_s": round(job.elapsed(), 1), "spent_usd": round(spent, 4),
        "cancel_requested": job.cancel_requested,
        "restarts_on_rerun": bool(step and step.restarts_on_rerun),
        "summary": pipeline.summary(job.stage, job) if job.done else None,
        "error": job.error,
    }


@router.get("/store/{slug}/run")
def run_json(request: Request, slug: str):
    return JSONResponse(run_status(request, slug, _store(request, slug)))


@router.post("/store/{slug}/run/cancel")
def run_cancel(request: Request, slug: str):
    _store(request, slug)
    job = request.app.state.jobs.get(slug)
    request.app.state.jobs.cancel(slug)
    key = job.stage if job is not None else "find"
    return _back(slug, key if key in pipeline.STEP_BY_KEY else "find")


@router.get("/store/{slug}/step/{key}")
def step_page(request: Request, slug: str, key: str, notice: str | None = None,
              query: str | None = None, estimate: int = 0):
    step = _step(key)
    store = _store(request, slug)
    state = load_state(store)
    cfg = _config(request)
    status = run_status(request, slug, store)
    this_run = status if status.get("stage") == key else None
    other_run = status if status.get("running") and status.get("stage") != key else None
    estimate_value, estimate_error = None, None
    watermark = state.watermarks.get("pubmed")
    from living_evidence.tools.schema.steps import search_on_record
    search = search_on_record(store) if key in ("find", "refresh") else None
    if step.paid and not (this_run and this_run["running"]):
        params = ({"query": query or search["query"]} if key == "find" else
                  {"query": search["query"], "mindate": watermark} if key == "refresh" else {})
        if key not in ("find", "refresh") or estimate:
            try:
                estimate_value = pipeline.estimate(key, store, cfg, request.app.state.config_path,
                                                   **params)
            except Exception as exc:     # shown on the page: no index, no protocol, offline
                estimate_error = f"{type(exc).__name__}: {exc}"
    fulltext = None
    if key == "fulltext":
        from living_evidence.webapp.routes import stages as stage_pages
        fulltext = stage_pages._fulltext_inventory(store)
        if fulltext["missing"]:
            fulltext["if_all_found"] = pipeline.cost_if_found(fulltext["missing"], cfg)
    statuses = pipeline.step_statuses(store, state)      # worked out once for the page
    templates = request.app.state.templates
    from living_evidence.tools.effective_settings import effective_settings
    return templates.TemplateResponse(request, "pipeline/step.html", {
        "settings": (effective_settings(pipeline.settings_key(key), cfg, store=store)
                     if step.paid else []),
        "fulltext": fulltext, "has_dashboard": (store / "dashboard.html").is_file(),
        "dashboard_outdated": key == "dashboard" and _synthesis_lacks_sources(store),
        "watermark": watermark, "search": search, "query_typed": bool(query),
        "find_last_run": (state.phases["find"].last_run or "")[:10] if "find" in state.phases else "",
        "later_steps": ([{"key": item.key, "title": item.title, "status": statuses[item.key]}
                         for item in pipeline.STEPS if item.key not in ("protocol", "find")]
                        if key == "refresh" else None),
        "synthesis_current": (None if statuses["synthesize"] in ("to run", "waiting")
                              else statuses["synthesize"] == "done"),
        "slug": slug, "project_name": state.project_name, "active": key,
        "current_path": str(request.url.path), "step": step, "steps": pipeline.STEPS,
        "status": statuses.get(key, "waiting"), "notice": notice,
        "estimate": estimate_value, "estimate_error": estimate_error,
        "run": this_run, "other_run": other_run,
        "query": query or (search["query"] if search else None) or "",
        "restart_note": pipeline.RESTART_NOTE, "keep_note": pipeline.KEEP_NOTE,
    })


@router.get("/store/{slug}/dashboard/view")
def dashboard_view(request: Request, slug: str):
    """The project's dashboard page itself, framed by the Dashboard step."""
    from fastapi.responses import FileResponse
    page = _store(request, slug) / "dashboard.html"
    if not page.is_file():
        raise HTTPException(404, "No dashboard yet: run Group by question.")
    return FileResponse(page, media_type="text/html", headers={"Cache-Control": "no-store"})


@router.get("/store/{slug}/studies/{study_id}")
def study_page(request: Request, slug: str, study_id: str):
    """One study: its identifiers, abstract and findings, each with its quote."""
    from living_evidence.tools.claims.curation import active_claim_paths
    from living_evidence.tools.pipeline.extract_run import local_fulltext_path
    from living_evidence.tools.schema.mdio import read_node
    store = _store(request, slug)
    path = store / "studies" / f"{study_id}.json"
    if "/" in study_id or not path.is_file():
        raise HTTPException(404, f"no study {study_id!r} in this project")
    study = read_node(path)
    findings = []
    for claim_path in active_claim_paths(store):
        claim = read_node(claim_path)
        if claim.study_id != study_id:
            continue
        f = claim.finding
        if f is not None and f.value is not None:
            ci = f" ({f.ci[0]} to {f.ci[1]})" if f.ci and len(f.ci) == 2 else ""
            result = f"{f.effect or ''} {f.value}{ci}".strip()
        else:
            result = (f.direction if f is not None else None) or "reported in words"
        span = next((s for s in (claim.evidence or []) if s.field == "finding"), None)
        findings.append({
            "claim_id": claim.claim_id, "outcome": claim.outcome.label,
            "population": claim.population.label, "intervention": claim.intervention.label,
            "comparator": claim.comparator.label if claim.comparator else None,
            "result": result, "quote": f.quote if f is not None else None,
            "section": (span.section.strip().lstrip("#").strip() if span and span.section else None)})
    identifiers = study.identifiers or {}
    state = load_state(store)
    return request.app.state.templates.TemplateResponse(request, "study.html", {
        "slug": slug, "project_name": state.project_name, "active": "dashboard",
        "study": study, "pmid": identifiers.get("pmid"), "doi": identifiers.get("doi"),
        "has_fulltext": local_fulltext_path(store / "fulltext", study_id, study=study) is not None,
        "abstract": study.body, "findings": findings})


@router.post("/store/{slug}/step/fulltext/upload")
async def fulltext_upload(request: Request, slug: str, files: list[UploadFile]):
    """File PDFs for studies without full text. Free: nothing is extracted."""
    from living_evidence.tools.ingest import run as ingest
    from living_evidence.webapp.routes.stages import _save_unique_upload
    store = _store(request, slug)
    if request.app.state.jobs.running(slug):
        return _back(slug, "fulltext", "Wait for the current run to finish before filing PDFs.")
    dest = store / "fulltext" / "ingest"
    dest.mkdir(parents=True, exist_ok=True)
    saved: set[str] = set()
    for upload in files:
        if upload.filename:
            saved.add(_save_unique_upload(dest, upload.filename, await upload.read()).name)
    if not saved:
        return _back(slug, "fulltext", "Choose one or more PDF files first.")
    return _back(slug, "fulltext", _filing_note(ingest.run_ingest(str(store)), saved))


_NOT_FILED = {
    "title_only_requires_confirmation": "matched a study by its title only, which needs "
                                        "confirming",
    "duplicate": "is for the same study as another PDF",
    "existing_fulltext_requires_resolution": "is for a study that already has full text",
}


def _filing_note(result: dict, uploaded: set[str]) -> str:
    """What happened to each PDF of this upload: filed to its study, or not and why.
    Only filed PDFs are promised to Extract."""
    filed = [item for item in result.get("matched") or [] if item.get("pdf") in uploaded]
    parts = []
    if filed:
        n = len(filed)
        parts.append(f"Filed {n} PDF{'s' if n != 1 else ''} to "
                     f"{'its study' if n == 1 else 'their studies'}. Extract will include "
                     f"{'it' if n == 1 else 'them'} after you confirm its estimate.")
    for name in result.get("unmatched") or []:
        if name in uploaded:
            parts.append(f"{name} matched no study in this project and was not filed.")
    for item in result.get("ambiguous") or []:
        if item.get("pdf") in uploaded:
            why = _NOT_FILED.get(item.get("reason"), "matched more than one study")
            parts.append(f"{item['pdf']} {why}, and was not filed.")
    for item in result.get("errors") or []:
        if item.get("pdf") in uploaded:
            parts.append(f"{item['pdf']} could not be read, and was not filed.")
    return " ".join(parts) or "The PDFs were not filed."


@router.post("/store/{slug}/step/{key}/run")
def step_run(request: Request, slug: str, key: str, confirm: str = Form(""),
             query: str = Form(""), retmax: int | None = Form(None)):
    step = _step(key)
    store = _store(request, slug)
    if step.paid and confirm != "yes":
        raise HTTPException(400, f"{step.title} costs money: confirm its estimate first.")
    cfg = _config(request)
    params = {"query": query.strip() or None, "retmax": retmax} if key == "find" else {}
    if key == "refresh":
        from living_evidence.tools.schema.steps import search_on_record
        state = load_state(store)
        params = {"query": search_on_record(store)["query"],
                  "mindate": state.watermarks.get("pubmed"), "retmax": retmax}
    run = pipeline.runner(key, store, cfg, request.app.state.config_path, **params)
    try:
        request.app.state.jobs.start(slug, key, store, run, cfg=cfg, paid=step.paid)
    except JobBusy as busy:
        running = pipeline.STEP_BY_KEY.get(busy.job.stage)
        return _back(slug, key, f"{running.title if running else busy.job.stage} is already "
                                "running for this project; wait for it or cancel it first.")
    except BudgetUsedUp as exc:
        return _back(slug, key, str(exc))
    return _back(slug, key)
