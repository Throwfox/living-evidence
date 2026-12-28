"""The dashboard inside the app: the questions, one page per question, how they are made,
and every finding. Drawn from the view model that the Dashboard step last wrote, with the
same templates as the public site; what a person marked is read live."""
from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response

from living_evidence.tools.dashboard.model import question_by_address
from living_evidence.tools.dashboard.render import AppLinks, DemoLinks, Pages, read_model
from living_evidence.tools.file_memory import remembered
from living_evidence.tools.state.io import load_state
from living_evidence.webapp import pipeline
from living_evidence.webapp.answers import one_look
from living_evidence.webapp.jobs import JobBusy

router = APIRouter()


def _store(request: Request, slug: str) -> Path:
    from living_evidence.webapp.routes.overview import store_dir
    return store_dir(request, slug)


def dashboard_model(store: Path) -> dict | None:
    """The view model in the project's dashboard, or None when there is none to show."""
    page = store / "dashboard.html"
    try:
        return remembered(page, read_model, "dashboard-model")
    except (OSError, ValueError):
        return None


@router.get("/store/{slug}/dashboard/notices")
def notices(request: Request, slug: str) -> list[dict[str, str]]:
    """What a reader should know before the questions, each with the page that settles it.
    The page asks for it once it is drawn: after a change, working it out takes a moment."""
    store, found = _store(request, slug), []
    with one_look():
        status = pipeline.project_statuses(store)
    state = load_state(store)
    if state.protocol_changed_at and state.dashboard_protocol_version != state.protocol.version:
        found.append({"text": "The research protocol changed after these results were made. Run the steps again before you rely on them.",
                      "link": f"/store/{slug}", "name": "Project steps"})
    if status.get("synthesize") != "done":
        found.append({"text": "The findings, standard terms, estimate classes or grouping rules changed after these questions were grouped.",
                      "link": f"/store/{slug}/step/synthesize", "name": "Group by question (free)"})
    elif status.get("dashboard") != "done":
        found.append({"text": "The questions were grouped again after this dashboard was built.",
                      "link": f"/store/{slug}/step/dashboard", "name": "Rebuild the dashboard (free)"})
    return found


def _marks(store: Path) -> dict[str, dict]:
    """By study: what a person marked or noted on it."""
    from living_evidence.tools.file_memory import shared_node
    from living_evidence.tools.review.abstract import load_abstract_reviews, review_key
    reviews = load_abstract_reviews(store)
    if not reviews:
        return {}
    studies = (shared_node(path) for path in (store / "studies").glob("*.json"))
    return {s.study_id: reviews[key] for s in studies if (key := review_key(s)) in reviews}


def _public(request: Request, store: Path, name: str, read):
    """`read(model)` for the public copy of the dashboard's model, kept while the dashboard is
    unchanged; None when there is no dashboard."""
    from living_evidence.tools.dashboard.public import public_model
    words = request.app.state.read_only.passage_words
    try:
        return remembered(store / "dashboard.html", lambda page: read(public_model(read_model(page), passage_words=words)),
                          f"dashboard-{name}-{words}")
    except (OSError, ValueError):
        return None


def _shown_model(request: Request, store: Path) -> dict | None:
    return _public(request, store, "public", lambda model: model) if request.app.state.read_only else dashboard_model(store)


def _demo_pages(request: Request, model: dict) -> Pages:
    from living_evidence.webapp.routes.pipeline import _config
    public = request.app.state.read_only
    return Pages(model, "public", settings=_config(request).get("public_site") or {},
                 demo={"notice": public.notice, "readme": public.readme})


def _page(request: Request, slug: str, draw, notice: str | None = None):
    """A page of the dashboard, or the way to building one."""
    store = _store(request, slug)
    model = _shown_model(request, store)
    if request.app.state.read_only:
        if model is None:
            return RedirectResponse(f"/store/{slug}/step/dashboard", status_code=303)
        return HTMLResponse(draw(_demo_pages(request, model), DemoLinks(slug)), headers={"Cache-Control": "no-cache"})
    if model is None:
        return RedirectResponse(f"/store/{slug}/step/dashboard?notice="
                                + quote("The dashboard has to be built again with this version. It is free."), status_code=303)
    pages = Pages(model, "internal", marks=_marks(store),
                  notices=[{"text": notice, "link": "", "name": ""}] if notice else [])
    return HTMLResponse(draw(pages, AppLinks(slug)), headers={"Cache-Control": "no-cache"})


@router.get("/store/{slug}/dashboard")
def dashboard(request: Request, slug: str, notice: str | None = None):
    store = _store(request, slug)
    if not (store / "synthesis" / "synthesis.json").is_file() and not request.app.state.read_only:   # from before question groups
        from living_evidence.webapp.routes.stages import dashboard_page
        return dashboard_page(request, slug)
    return _page(request, slug, lambda pages, links: pages.index(links), notice)


@router.get("/store/{slug}/dashboard/q/{address}")
def question(request: Request, slug: str, address: str):
    model = _shown_model(request, _store(request, slug))
    found = question_by_address(model, address) if model else None
    if model and found is None:
        raise HTTPException(404, "No such question in this project. It may have been regrouped.")
    if found and found["slug"] != address:          # its words changed; its key did not
        return RedirectResponse(AppLinks(slug).question(found["slug"]), status_code=307)
    return _page(request, slug, lambda pages, links: pages.question(found, links))


@router.get("/store/{slug}/dashboard/about")
def about(request: Request, slug: str):
    return _page(request, slug, lambda pages, links: pages.about(links))


def _tables(request: Request, slug: str) -> dict[str, dict]:
    """The public tables by name. Only the public copy of the app offers them: the ordinary app
    writes them with the public site."""
    from living_evidence.tools.dashboard.public import _csv, _tables as tables
    if not request.app.state.read_only:
        raise HTTPException(404, "The tables are part of the public site.")
    found = _public(request, _store(request, slug), "tables", lambda model: {
        name: {"name": name, "text": text, "rows": len(rows), "csv": _csv(rows, columns)}
        for name, text, rows, columns in tables(model)})
    return found or {}


@router.get("/store/{slug}/dashboard/data")
def data(request: Request, slug: str):
    files = list(_tables(request, slug).values())
    return _page(request, slug, lambda pages, links: pages.data(links, files))


@router.get("/store/{slug}/dashboard/data/{name}")
def table(request: Request, slug: str, name: str):
    found = _tables(request, slug).get(name)
    if found is None:
        raise HTTPException(404, "No such table.")
    return Response(found["csv"].encode("utf-8"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/store/{slug}/dashboard/findings")
def findings(request: Request, slug: str):
    return _page(request, slug, lambda pages, links: pages.findings(links, dict(request.query_params)))


@router.get("/store/{slug}/dashboard/view")
def dashboard_view(request: Request, slug: str, notice: str | None = None):
    """The older address. The page of a project without question groups is still shown here,
    framed by its Dashboard step."""
    store = _store(request, slug)
    if (store / "synthesis" / "synthesis.json").is_file():
        return RedirectResponse(f"/store/{slug}/dashboard" + (f"?notice={quote(notice)}" if notice else ""), status_code=307)
    page = store / "dashboard.html"
    if not page.is_file():
        raise HTTPException(404, "No dashboard yet: run Group by question.")
    return FileResponse(page, media_type="text/html", headers={"Cache-Control": "no-store"})


# ---- the public site ----

def public_site(request: Request, slug: str, store: Path) -> dict:
    """What the Dashboard step's page says about the public site."""
    import json
    from datetime import datetime
    from living_evidence.tools.dashboard.public import MARK, PASSAGE_WORDS, default_folder
    from living_evidence.webapp.routes.pipeline import _config
    settings = _config(request).get("public_site") or {}
    folder = default_folder(store)
    made = None
    try:
        facts = json.loads((folder / MARK).read_text(encoding="utf-8"))
        files = [p for p in folder.rglob("*") if p.is_file()]
        made = {"at": datetime.fromtimestamp((folder / MARK).stat().st_mtime).astimezone().isoformat(), "files": len(files),
                "bytes": sum(p.stat().st_size for p in files), "questions": facts.get("questions"),
                "older": (folder / MARK).stat().st_mtime < (store / "dashboard.html").stat().st_mtime}
    except (OSError, ValueError):
        pass
    return {"folder": str(folder), "made": made, "words": settings.get("passage_words", PASSAGE_WORDS),
            "report": bool(settings.get("report_url"))}


@router.post("/store/{slug}/dashboard/public-site")
def build_public_site(request: Request, slug: str):
    """Write the public site to its folder. Free, and nothing is put online."""
    from living_evidence.tools.dashboard.public import ExportRefused, export_site
    from living_evidence.webapp.routes.pipeline import _config
    store, cfg = _store(request, slug), _config(request)

    def run(control):
        control.on_progress({"phase": "public-site", "i": 0, "n": None, "detail": "writing and checking the pages"})
        try:
            return export_site(store, config=cfg)
        except ExportRefused as exc:
            more = len(exc.problems) - 3
            raise HTTPException(409, "the public site was not written. " + "; ".join(exc.problems[:3])
                                + (f"; and {more} more" if more > 0 else "")) from exc
    target = f"/store/{slug}/step/dashboard"
    try:
        request.app.state.jobs.start(slug, "public-site", store, run, paid=False)
    except JobBusy as busy:
        target += "?notice=" + quote(f"{pipeline.run_title(busy.job.stage)} is already running for this project; wait for it first.")
    return RedirectResponse(target + "#public-site", status_code=303)
