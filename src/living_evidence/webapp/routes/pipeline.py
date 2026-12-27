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

# What can be done again for one study, from the abstract check's results.
REDO = {"extract": "Extract this study again", "fidelity": "Check this abstract again"}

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
        "running": not job.done, "done": job.done, "stage": job.stage, "study_id": job.study_id,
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
    if job is not None and job.study_id:
        return RedirectResponse(f"/store/{slug}/studies/{job.study_id}/redo/{key}", status_code=303)
    return _back(slug, key if key in pipeline.STEP_BY_KEY else "find")


@router.get("/store/{slug}/step/{key}")
def step_page(request: Request, slug: str, key: str, notice: str | None = None,
              query: str | None = None, estimate: int = 0, show: str = "all", page: int = 1):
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
        **(_abstract_results(store, show) if key == "fidelity" else {}),
        **(_repeats(store, show, page) if key == "extract" else {}),
        "restart_note": pipeline.RESTART_NOTE, "keep_note": pipeline.KEEP_NOTE,
    })


def _abstract_results(store: Path, show: str) -> dict:
    """The abstract check's results for the page, filtered: a verdict, "open" (needs a
    look and not reviewed yet) or "flagged"; anything else shows every study."""
    from living_evidence.tools.fidelity.results import VERDICT_TEXT, abstract_results
    results = abstract_results(store)
    studies = results["studies"]
    reviewed = lambda s: bool((s["review"] or {}).get("reviewed"))        # noqa: E731
    filters = [("all", "All", len(studies)),
               ("open", "To review", sum(s["verdict"] != "supported" and not reviewed(s)
                                         for s in studies))]
    filters += [(verdict, VERDICT_TEXT[verdict].capitalize(), n)
                for verdict, n in results["counts"].items()]
    if results["flagged"]:
        filters.append(("flagged", "Flagged", results["flagged"]))
    if show not in {key for key, _, _ in filters}:
        show = "all"
    if show == "open":
        studies = [s for s in studies if s["verdict"] != "supported" and not reviewed(s)]
    elif show == "flagged":
        studies = [s for s in studies if (s["review"] or {}).get("flagged")]
    elif show != "all":
        studies = [s for s in studies if s["verdict"] == show]
    return {"results": {**results, "studies": studies, "total": len(results["studies"])},
            "filters": filters, "show": show, "verdict_text": VERDICT_TEXT}


REPEAT_LISTS = (("conflicts", "Intervals that disagree"), ("time_window", "Time window on one side only"),
                ("possible", "Possible repeats, kept"), ("all", "Everything set aside"))
REPEATS_PER_PAGE = 20


def _repeats(store: Path, show: str, page: int) -> dict:
    """The findings set aside as repeats, and the pairs a person should look at."""
    from living_evidence.tools.claims.repeats_store import REPEATS_DIR, review_rows, with_findings
    if not (store / REPEATS_DIR / "record.json").is_file():
        return {"repeats": None}
    lists = review_rows(store)
    show = show if show in lists else "conflicts"
    rows = lists[show]
    pages = max(1, -(-len(rows) // REPEATS_PER_PAGE))
    page = min(max(page, 1), pages)
    first = (page - 1) * REPEATS_PER_PAGE
    return {"repeats": {
        "tabs": [(key, name, len(lists[key])) for key, name in REPEAT_LISTS], "show": show,
        "open": sum(not r["decided"] for r in rows), "total": len(rows), "page": page, "pages": pages,
        "set_aside": len(lists["all"]),
        "rows": with_findings(store, rows[first:first + REPEATS_PER_PAGE])}}


@router.post("/store/{slug}/repeats")
def repeats_action(request: Request, slug: str, action: str = Form(""), key: str = Form(""),
                   keep: str = Form(""), note: str = Form(""), show: str = Form("conflicts"),
                   page: int = Form(1)):
    """Look for repeats, or record what a person decided about one. Free."""
    from living_evidence.tools.claims import repeats_store
    store = _store(request, slug)
    if request.app.state.jobs.running(slug):
        return _back(slug, "extract", "Wait for the current run to finish, then try again.")
    try:
        if action == "find":
            done = repeats_store.set_repeats_aside(store)
            notice = (f"{done['set_aside']} findings set aside; {done['remaining']} in use, "
                      f"{done['possible']} possible pairs to look at.")
        elif action == "same":
            pair = key.split("|")
            if len(pair) != 2 or keep not in pair:
                raise ValueError("choose which finding to keep")
            repeats_store.set_aside_by_hand(store, next(c for c in pair if c != keep), keep, note=note or None)
            notice = "One finding set aside; the other is kept."
        elif action == "restore":
            repeats_store.restore_repeats(store, [key])
            notice = "Put back. It will not be set aside again."
        else:
            repeats_store.decide(store, key, action, note=note or None)
            notice = "Saved."
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return RedirectResponse(f"/store/{slug}/step/extract?show={quote(show)}&page={page}"
                            f"&notice={quote(notice)}#repeats", status_code=303)


def _study(store: Path, study_id: str):
    from living_evidence.tools.schema.mdio import read_node
    path = store / "studies" / f"{study_id}.json"
    if "/" in study_id or not path.is_file():
        raise HTTPException(404, f"no study {study_id!r} in this project")
    return read_node(path)


@router.post("/store/{slug}/studies/{study_id}/abstract-review")
def abstract_review(request: Request, slug: str, study_id: str, action: str = Form(""),
                    note: str = Form(""), show: str = Form("all")):
    """Mark a study's check as reviewed, or flag it on the dashboard. Free."""
    from living_evidence.tools.dashboard.build import build_dashboard
    from living_evidence.tools.review.abstract import record_abstract_review
    store = _store(request, slug)
    _study(store, study_id)
    changes = {"review": {"reviewed": True, "note": note}, "unreview": {"reviewed": False},
               "flag": {"flagged": True, "note": note}, "unflag": {"flagged": False}}
    if action not in changes:
        raise HTTPException(400, f"no action named {action!r}")
    record_abstract_review(store, study_id, **changes[action])
    notice = None
    if action in ("flag", "unflag"):
        if not (store / "dashboard.html").is_file():
            notice = "Saved. The dashboard is not built yet; it will show the flag once it is."
        elif request.app.state.jobs.running(slug):
            notice = "Saved. Rebuild the dashboard after the current run to show the change."
        else:
            build_dashboard(store)
            notice = "Saved, and the dashboard was rebuilt."
    target = f"/store/{slug}/step/fidelity?show={quote(show)}"
    if notice:
        target += "&notice=" + quote(notice)
    return RedirectResponse(f"{target}#study-{study_id}", status_code=303)


@router.get("/store/{slug}/studies/{study_id}/redo/{key}")
def redo_page(request: Request, slug: str, study_id: str, key: str, notice: str | None = None):
    """One study again: the estimate, a confirm button, then what it leaves to rerun."""
    from living_evidence.tools.fidelity.run import claims_by_study
    from living_evidence.tools.state.step_status import study_steps_waiting
    store = _store(request, slug)
    if key not in REDO:
        raise HTTPException(404, f"{key!r} cannot be run for one study")
    study = _study(store, study_id)
    status = run_status(request, slug, store)
    mine = status.get("stage") == key and status.get("study_id") == study_id
    running = bool(status.get("running"))
    estimate_value, estimate_error = None, None
    if not running:
        try:
            estimate_value = pipeline.estimate(key, store, _config(request),
                                               request.app.state.config_path, study_id=study_id)
        except Exception as exc:     # shown on the page
            estimate_error = f"{type(exc).__name__}: {exc}"
    waiting = [] if running else [
        {**item, "title": pipeline.STEP_BY_KEY[item["key"]].title}
        for item in study_steps_waiting(store, study_id)]
    return request.app.state.templates.TemplateResponse(request, "pipeline/redo.html", {
        "slug": slug, "project_name": load_state(store).project_name, "active": "fidelity",
        "current_path": str(request.url.path), "key": key, "heading": REDO[key], "study": study,
        "findings": len(claims_by_study(store).get(study_id, [])),
        "later": [pipeline.STEP_BY_KEY[k].title for k in ("fidelity", "code", "label", "synthesize")],
        "run": status if mine else None, "notice": notice,
        "other_run": status if running and not mine else None,
        "estimate": estimate_value, "estimate_error": estimate_error, "waiting": waiting})


@router.post("/store/{slug}/studies/{study_id}/redo/{key}")
def redo_run(request: Request, slug: str, study_id: str, key: str, confirm: str = Form("")):
    store = _store(request, slug)
    if key not in REDO:
        raise HTTPException(404, f"{key!r} cannot be run for one study")
    _study(store, study_id)
    if confirm != "yes":
        raise HTTPException(400, f"{REDO[key]} costs money: confirm its estimate first.")
    cfg = _config(request)
    run = pipeline.runner(key, store, cfg, request.app.state.config_path, study_id=study_id)
    target = f"/store/{slug}/studies/{study_id}/redo/{key}"
    try:
        request.app.state.jobs.start(slug, key, store, run, cfg=cfg, study_id=study_id)
    except JobBusy as busy:
        running = pipeline.STEP_BY_KEY.get(busy.job.stage)
        target += "?notice=" + quote(f"{running.title if running else busy.job.stage} is already "
                                     "running for this project; wait for it or cancel it first.")
    except BudgetUsedUp as exc:
        target += "?notice=" + quote(str(exc))
    return RedirectResponse(target, status_code=303)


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
