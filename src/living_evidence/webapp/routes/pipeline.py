"""Step pages: estimate, confirm, run in the background, follow progress, cancel."""
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse

from living_evidence.tools.config import strip_placeholders
from living_evidence.tools.sources.first_authors import read_first_authors
from living_evidence.tools.state.io import load_state, state_path
from living_evidence.webapp import pipeline, step_results
from living_evidence.webapp.answers import answer, one_look
from living_evidence.webapp.first_look import page_or_checking
from living_evidence.webapp.jobs import BudgetUsedUp, JobBusy
from living_evidence.webapp.view_mode import keep_view, view_of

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


def _dashboard_card(request: Request, slug: str, store: Path, status: dict) -> dict:
    """The Dashboard step's own part of its page: the way in, and the public site."""
    from living_evidence.webapp.routes.dashboard import dashboard_model, public_site
    grouped = (store / "synthesis" / "synthesis.json").is_file()
    model = dashboard_model(store) if grouped else None
    # The public copy says nothing about folders on the server.
    own = model and not request.app.state.read_only
    return {"dashboard_outdated": _synthesis_lacks_sources(store), "grouped": grouped,
            "dashboard_counts": model["counts"] if model else None,
            "public_site": public_site(request, slug, store) if own else None,
            "site_run": status if status.get("stage") == pipeline.PUBLIC_SITE else None}


def _cancel_note(job) -> str:
    """What a cancelled run is still doing: calls already sent are paid for, so they are
    waited for."""
    sent = job.meter.in_flight if job.meter is not None else 0
    if not sent:
        return "Cancelling. The run stops before its next model call."
    return ("Cancelling. No new model calls start. Waiting for the "
            f"{f'{sent} calls' if sent > 1 else 'one call'} already sent to come back.")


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
        "title": pipeline.run_title(job.stage),
        "href": f"/store/{slug}/" + ("saved" if job.stage in pipeline.SAVING else
                                      "step/dashboard#public-site" if job.stage == pipeline.PUBLIC_SITE else f"step/{job.stage}"),
        "frame": frame, "elapsed_s": round(job.elapsed(), 1), "spent_usd": round(spent, 4),
        "cancel_requested": job.cancel_requested,
        "cancel_note": _cancel_note(job) if job.cancel_requested and not job.done else None,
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
    if job is not None and job.study_id and key in REDO:
        return RedirectResponse(f"/store/{slug}/studies/{job.study_id}/redo/{key}", status_code=303)
    return _back(slug, key if key in pipeline.STEP_BY_KEY else "find")


@router.get("/store/{slug}/step/{key}")
def step_page(request: Request, slug: str, key: str, notice: str | None = None,
              query: str | None = None, estimate: int = 0, show: str = "all", page: int = 1):
    step, store = _step(key), _store(request, slug)

    def build():
        return _step_page(request, slug, step, store, notice, query, estimate, show, page)
    if estimate:                          # asks PubMed for a count: once is enough
        with one_look():
            return keep_view(request, build())
    return keep_view(request, page_or_checking(request, build, lambda: {
        "slug": slug, "active": key, "project_name": load_state(store).project_name,
        "title": step.title, "text": step.description}))


def _step_page(request: Request, slug: str, step: pipeline.Step, store: Path, notice: str | None,
               query: str | None, estimate: int, show: str, page: int):
    key = step.key
    state = load_state(store)
    cfg = _config(request)
    status = run_status(request, slug, store)
    this_run = status if status.get("stage") == key else None
    other_run = (status if status.get("running") and status.get("stage") != key
                 and not (key == "dashboard" and status["stage"] == pipeline.PUBLIC_SITE) else None)
    estimate_value, estimate_error = None, None
    watermark = state.watermarks.get("pubmed")
    from living_evidence.tools.schema.steps import search_on_record
    search = search_on_record(store) if key in ("find", "refresh") else None
    public = request.app.state.read_only
    if step.paid and not (this_run and this_run["running"]) and not public:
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
        fulltext = dict(answer(store, "fulltext", lambda: stage_pages._fulltext_inventory(store)))
        if fulltext["missing"] and not public:
            fulltext["if_all_found"] = pipeline.cost_if_found(fulltext["missing"], cfg)
    statuses = pipeline.project_statuses(store)      # worked out once for the page
    said = (step_results.summary(store, key, cfg, request.app.state.config_path)
            if view_of(request) == "simple" else None)
    templates = request.app.state.templates
    from living_evidence.tools.effective_settings import effective_settings
    return templates.TemplateResponse(request, "pipeline/step.html", {
        "said": said, "run_open": (said is None or statuses.get(key) != "done" or bool(estimate) or key == "refresh"
                                   or bool(fulltext and fulltext["missing"])),
        "settings": (effective_settings(pipeline.settings_key(key), cfg, store=store)
                     if step.paid and not public else []),
        "fulltext": fulltext, "has_dashboard": (store / "dashboard.html").is_file(),
        **(_dashboard_card(request, slug, store, status) if key == "dashboard" else {}),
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
        **_saved_results(request, store, key, cfg, state),
        "restart_note": pipeline.RESTART_NOTE, "keep_note": pipeline.KEEP_NOTE,
    })


def _saved_results(request: Request, store: Path, key: str, cfg: dict, state) -> dict:
    """What the step left in the project, for the steps with a results view of their own."""
    query, link = request.query_params, step_results.linker(store.name, key, request.query_params)
    if key == "find":
        view = step_results.find_view(store, query)
    elif key == "extract":
        view = step_results.extract_view(store, query, state.spend_usd.get("extract"))
    elif key == "code":
        view = step_results.term_view(store, query, cfg, request.app.state.config_path)
    elif key == "label":
        view = step_results.estimate_view(store, query)
    else:
        return {}
    return {**view, "link": link}


@router.get("/store/{slug}/terms/answers")
def term_answers(request: Request, slug: str, facet: str, label: str):
    """What the models said about one term: a piece of the Standardize terms page."""
    store = _store(request, slug)
    row = step_results.find_term(store, facet, label)
    if row is None:
        raise HTTPException(404, "no such term in this project")
    return request.app.state.templates.TemplateResponse(request, "pipeline/_term_answers.html", {
        "said": step_results.term_reading(store, request.app.state.config_path, row)})


@router.post("/store/{slug}/terms/decision")
def term_decision(request: Request, slug: str, facet: str = Form(""), label: str = Form(""),
                  means: str = Form(""), concept_ids: str = Form("")):
    """Record what a wording means, or take the decision back. Free; runs nothing."""
    from living_evidence.tools.review.terms import decide_term
    from living_evidence.tools.schema.steps import StepError, open_vocabulary
    store = _store(request, slug)
    if request.app.state.jobs.running(slug):
        return _back(slug, "code", "Wait for the current run to finish, then try again.")
    try:
        ids = [int(i) for i in concept_ids.split(",") if i.strip()] if means == "concept" else []
        vocabulary = open_vocabulary(_config(request), request.app.state.config_path) if ids else None
        decide_term(store, facet, label, means, concept_ids=ids, vocabulary=vocabulary)
        notice = ("Taken back." if means == "undo" else "Saved.") + (
            " Run Group by question again (free) to bring the questions and the dashboard up to date.")
    except (ValueError, StepError) as exc:
        notice = f"Nothing was changed: {exc}"
    return _back(slug, "code", notice)


@router.post("/store/{slug}/studies/{study_id}/screening")
def screening_change(request: Request, slug: str, study_id: str, action: str = Form(""), note: str = Form(""),
                     records: str = Form("all")):
    """Change the screening decision of one record, or take the change back. Free."""
    from living_evidence.tools.review import screening
    from living_evidence.tools.schema import steps
    store = _store(request, slug)
    if action not in ("exclude", "include", "undo"):
        raise HTTPException(400, f"no action named {action!r}")
    if request.app.state.jobs.running(slug):
        return _back(slug, "find", "Wait for the current run to finish, then try again.")
    if "/" in study_id or not any((store / d / f"{study_id}.json").is_file() for d in screening.FOLDERS):
        raise HTTPException(404, f"no record {study_id!r} in this project")
    try:
        if action == "undo":
            done = screening.undo_decision(store, study_id)
        else:
            gate = (steps.citation_gate(_config(request), request.app.state.config_path)
                    if action == "include" else None)
            done = screening.change_decision(store, study_id, action, note=note, gate=gate)
        notice = f"Saved: now {done['decision']}."
        if done["findings"]:
            notice += (f" {done['findings']} findings were set aside." if action == "exclude" else
                       f" {done['findings']} findings are in use again.")
            notice += " Run Group by question again to bring the questions and the dashboard up to date."
    except (ValueError, steps.StepError) as exc:
        notice = f"Nothing was changed: {exc}"
    return RedirectResponse(f"/store/{slug}/step/find?records={quote(records)}&notice={quote(notice)}#records",
                            status_code=303)


@router.post("/store/{slug}/screening/counts")
def screening_counts(request: Request, slug: str, action: str = Form("save"), screened: str = Form(""),
                     included: str = Form(""), excluded: str = Form(""), search_date: str = Form(""),
                     sources: str = Form("")):
    """Keep screening counts a person types in for a search this project did not run."""
    from living_evidence.tools.review.screening import record_hand_counts
    store = _store(request, slug)
    try:
        if action == "clear":
            record_hand_counts(store, clear=True)
        else:
            record_hand_counts(store, screened=int(screened), included=int(included), excluded=int(excluded),
                               search_date=search_date, sources=sources)
        notice = "Saved."
    except ValueError as exc:
        notice = ("Nothing was saved: enter the three counts as whole numbers." if "invalid literal" in str(exc)
                  else f"Nothing was saved: {exc}")
    return RedirectResponse(f"/store/{slug}/step/find?notice={quote(notice)}#flow", status_code=303)


@router.get("/store/{slug}/screening/flow.{kind}")
def screening_flow(request: Request, slug: str, kind: str):
    """The flow of records as a file: a picture or plain text."""
    from fastapi.responses import Response
    from living_evidence.tools.find.results import flow, flow_svg, flow_text
    store = _store(request, slug)
    if kind not in ("svg", "txt"):
        raise HTTPException(404, "the flow comes as svg or txt")
    text = flow_svg(flow(store)) if kind == "svg" else flow_text(flow(store))
    return Response(text, media_type="image/svg+xml" if kind == "svg" else "text/plain",
                    headers={"Content-Disposition": f'attachment; filename="{slug}-flow.{kind}"',
                             "X-Content-Type-Options": "nosniff"})


def _abstract_results(store: Path, show: str) -> dict:
    """The abstract check's results for the page, filtered: a verdict, "open" (needs a
    look and not reviewed yet) or "flagged"; anything else shows every study."""
    from living_evidence.tools.fidelity.results import VERDICT_TEXT, abstract_results
    results = answer(store, "abstract results", lambda: abstract_results(store))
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


REPEAT_LISTS = (("conflicts", "Numbers that disagree"), ("time_window", "Time window on one side only"),
                ("possible", "Possible repeats, kept"), ("all", "Everything set aside"))
REPEATS_PER_PAGE = 20


def _repeats(store: Path, show: str, page: int) -> dict:
    """The findings set aside as repeats, and the pairs a person should look at."""
    from living_evidence.tools.claims.repeats_store import REPEATS_DIR, review_rows, with_findings
    if not (store / REPEATS_DIR / "record.json").is_file():
        return {"repeats": None}
    lists = answer(store, "repeats", lambda: review_rows(store))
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
                   page: int = Form(1), study: str = Form("")):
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
    if study:
        return RedirectResponse(f"/store/{slug}/studies/{quote(study, safe='')}#{quote(key)}", status_code=303)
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
                    note: str = Form(""), show: str = Form("all"), back: str = Form("")):
    """Mark a study's check as reviewed, or flag it on the dashboard. Free. The buttons of
    the Simple view and of a question's page (`back`) carry no note, so one already there stays."""
    from living_evidence.tools.dashboard.build import build_dashboard
    from living_evidence.tools.review.abstract import record_abstract_review
    store = _store(request, slug)
    _study(store, study_id)
    noted = {} if back else {"note": note}
    changes = {"review": {"reviewed": True, **noted}, "unreview": {"reviewed": False},
               "flag": {"flagged": True, **noted}, "unflag": {"flagged": False}}
    if action not in changes:
        raise HTTPException(400, f"no action named {action!r}")
    record_abstract_review(store, study_id, **changes[action])
    notice = None
    if action in ("flag", "unflag"):
        if not (store / "dashboard.html").is_file():
            notice = "Saved. The dashboard is not built yet; it will show the flag once it is."
        else:
            try:
                request.app.state.jobs.start(slug, "dashboard", store, lambda control: build_dashboard(store),
                                             paid=False)
                notice = "Saved. The dashboard is being rebuilt to show it."
            except JobBusy:
                notice = "Saved. Rebuild the dashboard after the current run to show the change."
    if re.fullmatch(rf"/store/{re.escape(slug)}/dashboard/q/[a-z0-9-]+(?:#study=\d+)?", back):
        return RedirectResponse(back, status_code=303)           # the page shows it at once
    if back == "attention":               # from the Simple view's list: stay on it
        return _back(slug, "fidelity", notice or "Saved.")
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
        target += "?notice=" + quote(f"{pipeline.run_title(busy.job.stage)} is already "
                                     "running for this project; wait for it or cancel it first.")
    except BudgetUsedUp as exc:
        target += "?notice=" + quote(str(exc))
    return RedirectResponse(target, status_code=303)


@router.get("/store/{slug}/studies/{study_id}")
def study_page(request: Request, slug: str, study_id: str, show: str = "all"):
    """One study: its identifiers, abstract and findings, each with its quote and place."""
    from living_evidence.tools.extract.results import finding_rows
    from living_evidence.tools.pipeline.extract_run import local_fulltext_path
    from living_evidence.webapp.routes.stages import _claim_inventory
    store = _store(request, slug)
    study = _study(store, study_id)
    findings = finding_rows(store, study_id, _claim_inventory(store)[0])
    kind = lambda f: (f["disagreement"] or {}).get("kind")        # noqa: E731
    tests = [("all", "All", lambda f: True), ("disagree", "One result, two values", lambda f: bool(f["two_values"])),
             ("to_check", "Another number to check", lambda f: kind(f) == "differs"),
             ("rounding", "Rounding only", lambda f: kind(f) == "rounding"),
             ("check", "Not confirmed in the paper", lambda f: bool(f["check"])),
             ("repeated", "Printed more than once", lambda f: bool(f["repeats"])),
             ("words", "In words only", lambda f: not f["numeric"]),
             ("no_place", "Place not recorded", lambda f: f["place"] is None)]
    filters = [(key, name, sum(map(test, findings))) for key, name, test in tests]
    keep = next((test for key, _, test in tests if key == show), None)
    identifiers = study.identifiers or {}
    return request.app.state.templates.TemplateResponse(request, "study.html", {
        "slug": slug, "project_name": load_state(store).project_name, "active": "dashboard",
        "first_author": read_first_authors(store).get(str(identifiers.get("pmid"))),
        "study": study, "pmid": identifiers.get("pmid"), "doi": identifiers.get("doi"),
        "has_fulltext": local_fulltext_path(store / "fulltext", study_id, study=study) is not None,
        "abstract": study.body, "findings": [f for f in findings if keep is None or keep(f)],
        "total": len(findings), "filters": [f for f in filters if f[2]], "show": show if keep else "all"})


@router.post("/store/{slug}/step/fulltext/upload")
async def fulltext_upload(request: Request, slug: str, files: list[UploadFile], study_id: str = Form("")):
    """File PDFs for studies without full text. Free: nothing is extracted. Each PDF goes to
    the study it names; one uploaded for `study_id` that is another study's paper says so."""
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
    result = ingest.run_ingest(str(store))
    note = _filing_note(result, saved)
    elsewhere = [m for m in result.get("matched") or [] if m.get("pdf") in saved and m["study_id"] != study_id]
    if study_id and elsewhere:
        meant = _called(store, study_id)
        note += "".join(f" {m['pdf']} is the paper of {_called(store, m['study_id'])}, so it was filed there "
                        f"and not to {meant}." for m in elsewhere)
    return _back(slug, "fulltext", note)


def _called(store: Path, study_id: str) -> str:
    """How a message names a study."""
    from living_evidence.tools.step_summary import name
    study = _study(store, study_id)
    pmid = str((study.identifiers or {}).get("pmid") or "")
    author = read_first_authors(store).get(pmid)
    return (name({"study_id": study_id, "first_author": author, "year": study.year, "pmid": pmid}) if author else
            f"PMID {pmid}" if pmid else f"“{study.title}”")


@router.post("/store/{slug}/studies/{study_id}/fulltext-search")
def fulltext_search(request: Request, slug: str, study_id: str):
    """Look for one study's open full text again. Free."""
    store, cfg = _store(request, slug), _config(request)
    _study(store, study_id)
    run = pipeline.runner("fulltext", store, cfg, request.app.state.config_path, study_id=study_id)
    try:
        request.app.state.jobs.start(slug, "fulltext", store, run, cfg=cfg, paid=False, study_id=study_id)
    except JobBusy as busy:
        return _back(slug, "fulltext", f"{pipeline.run_title(busy.job.stage)} is already running for this "
                                       "project; wait for it or cancel it first.")
    return _back(slug, "fulltext")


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
    run = pipeline.runner(key, store, cfg, request.app.state.config_path,
                          pubmed_fetch=request.app.state.pubmed_fetch, **params)
    try:
        request.app.state.jobs.start(slug, key, store, run, cfg=cfg, paid=step.paid)
    except JobBusy as busy:
        return _back(slug, key, f"{pipeline.run_title(busy.job.stage)} is already "
                                "running for this project; wait for it or cancel it first.")
    except BudgetUsedUp as exc:
        return _back(slug, key, str(exc))
    return _back(slug, key)
