"""The "Back up & share" page, and opening a shared project.

Sharing, backing up and restoring run in the background like a step, so none of them
can overlap a step of the same project. The work itself is in `tools/state/saved.py`.
"""
from __future__ import annotations

import json
import shutil
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from starlette.background import BackgroundTask

from living_evidence.tools.state import saved
from living_evidence.tools.state.bundle import BUNDLE_EXTENSION, CheckpointBundleError, _hash_file
from living_evidence.tools.state.checkpoint import checkpoint_dir
from living_evidence.tools.state.importer import CheckpointImportError, import_checkpoint_bundle
from living_evidence.tools.state.io import load_state, state_path
from living_evidence.webapp import pipeline
from living_evidence.webapp.first_look import page_or_checking
from living_evidence.webapp.jobs import JobBusy
from living_evidence.webapp.routes.home import _slug_base, stores_root

router = APIRouter()
size = saved.size_label


def local_time(value: str | None) -> str:
    """A saved time in this computer's time zone; the page redoes it in the reader's own."""
    try:
        when = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return "unknown"
    when = when.astimezone()
    return f"{when:%b} {when.day}, {when.year}, {when.hour % 12 or 12}:{when:%M %p}"


def local_date(value: str | None) -> str:
    return local_time(value).rsplit(",", 1)[0]


def _store(request: Request, slug: str) -> Path:
    store = request.app.state.stores_root / slug
    if not state_path(store).exists():
        raise HTTPException(404, f"no store named {slug!r}")
    return store


def _folder(request: Request) -> Path:
    return request.app.state.bundles_root.expanduser().resolve(strict=False)


def _package(request: Request, name: str) -> Path:
    if not name or Path(name).name != name or not name.endswith(BUNDLE_EXTENSION):
        raise HTTPException(400, "choose a package from the list")
    path = _folder(request) / name
    if path.is_symlink() or not path.is_file():
        raise HTTPException(404, "there is no such package")
    return path


def _home(slug: str, **query: str) -> RedirectResponse:
    text = "&".join(f"{key}={quote(value)}" for key, value in query.items())
    return RedirectResponse(f"/store/{slug}/saved" + (f"?{text}" if text else ""), status_code=303)


def _back(request: Request, slug: str, **query: str) -> RedirectResponse:
    if slug and state_path(request.app.state.stores_root / slug).exists():
        return _home(slug, **query)
    return RedirectResponse("/", status_code=303)


def _busy_text(stage: str) -> str:
    return f"{pipeline.run_title(stage)} is running for this project. Wait for it to finish, or cancel it."


def _run_in_a_terminal(store: Path) -> bool:
    """A step started from the command line reports here too; one that stopped reporting has ended."""
    try:
        frame = json.loads((store / ".progress.json").read_text(encoding="utf-8"))
        updated = datetime.fromisoformat(str(frame["updated"]).replace("Z", "+00:00"))
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return not frame.get("done") and datetime.now(timezone.utc) - updated < timedelta(minutes=10)


def _start(request: Request, slug: str, stage: str, work) -> RedirectResponse:
    store = _store(request, slug)
    try:
        if request.app.state.jobs.running(slug) is None and _run_in_a_terminal(store):
            return _home(slug, problem="A step started in a terminal is running for this project. "
                                       "Wait for it to finish.")
        request.app.state.jobs.start(slug, stage, store, lambda control: work(store, control), paid=False)
    except JobBusy as busy:
        return _home(slug, problem=_busy_text(busy.job.stage))
    return _home(slug)


# --- the page ---------------------------------------------------------------------

def _open_form(request: Request, **chosen) -> dict:
    """What the "Open a shared project" form offers."""
    packages = [row for row in saved.list_packages(_folder(request)) if not row["unreadable"]]
    taken = _taken(request)
    for row in packages:
        row["free_name"] = _free_name(row["project"], taken)
    return {"packages": packages, "folder": _folder(request), "open_problem": None, "chosen": "",
            "new_name": "", **chosen}


def _job_card(job, folder: Path) -> dict | None:
    """What the last share, backup or restore did, until another run replaces it."""
    if job is None or job.stage not in pipeline.SAVING:
        return None
    card = {"stage": job.stage, "running": not job.done, "title": pipeline.run_title(job.stage),
            "elapsed": int(job.elapsed()), "problem": None, "result": None}
    if job.done:
        card["problem"] = (job.error or "").removeprefix("SavedError: ") or None
        card["result"] = job.result if not card["problem"] else None
        if job.stage == "share" and card["result"] and not (folder / card["result"]["file"]).is_file():
            return None                                      # shared, then deleted from the list
    return card


def _confirm(store: Path, rows: list[dict], restore: str, delete: str) -> dict | None:
    wanted = restore or delete
    row = next((r for r in rows if wanted and wanted in (r.get("key"), r.get("file"))), None)
    if row is None or (restore and row["kind"] != "backup"):
        return None
    ask = {"action": "restore" if restore else "delete", "row": row}
    if restore:
        now, then = load_state(store).protocol, None
        try:
            then = load_state(checkpoint_dir(store, *saved.parse_key(row["key"]))).protocol
        except (OSError, ValueError):
            pass
        if now and then and now.version != then.version:
            ask["protocol"] = (now.version, then.version)
        from living_evidence.tools.claims.curation import active_claim_paths
        ask["findings_now"] = len(active_claim_paths(store))
    else:
        ask["only_backup"] = row["kind"] == "backup" and sum(r["kind"] == "backup" for r in rows) == 1
    return ask


def _render(request: Request, slug: str, *, status_code: int = 200, restore: str = "", delete: str = "",
            problem: str | None = None, notice: str | None = None, **form):
    store, folder = _store(request, slug), _folder(request)
    state = load_state(store)
    rows = sorted(saved.list_backups(store) + saved.list_packages(folder),
                  key=lambda row: row["saved_at"], reverse=True)
    for row in rows:
        row["here"] = row["kind"] == "backup" or row.get("store") == store.name
    job = request.app.state.jobs.get(slug)
    busy = _busy_text(job.stage) if job is not None and not job.done and job.stage not in pipeline.SAVING else None
    return request.app.state.templates.TemplateResponse(request, "saved.html", {
        "slug": slug, "project_name": state.project_name, "active": "saved",
        "default_name": saved.default_name(state.project_name or slug),
        "rows": rows, "used": sum(row["bytes"] for row in rows), "free": shutil.disk_usage(store).free,
        "share_problem": saved.share_problem(store), "outdated": saved.dashboard_outdated(store),
        "job": _job_card(job, folder), "busy": busy,
        "confirm": _confirm(store, rows, restore, delete), "problem": problem, "notice": notice,
        "can_show": request.app.state.show_file is not None, **_open_form(request, **form),
    }, status_code=status_code)


@router.get("/store/{slug}/saved")
def saved_page(request: Request, slug: str, restore: str = "", delete: str = "",
               problem: str | None = None, notice: str | None = None):
    store = _store(request, slug)
    return page_or_checking(
        request, lambda: _render(request, slug, restore=restore, delete=delete, problem=problem, notice=notice),
        lambda: {"slug": slug, "active": "saved", "project_name": load_state(store).project_name,
                 "title": "Back up & share", "text": "Your backups, and packages to share."})


@router.get("/store/{slug}/checkpoints")
@router.get("/store/{slug}/checkpoints/export")
def older_address(slug: str):
    return _home(slug)


# --- share, back up, restore, delete ------------------------------------------------

@router.post("/store/{slug}/saved/share")
def share(request: Request, slug: str, name: str = Form("")):
    folder = _folder(request)
    return _start(request, slug, "share", lambda store, control: saved.share_project(
        store, folder, name=name, on_progress=control.on_progress))


@router.post("/store/{slug}/saved/backup")
def back_up(request: Request, slug: str, name: str = Form(""), note: str = Form("")):
    return _start(request, slug, "backup", lambda store, control: saved.save_backup(store, name=name, note=note))


def _backup(request: Request, slug: str, key: str) -> Path:
    store = _store(request, slug)
    if not any(row["key"] == key for row in saved.list_backups(store)):
        raise HTTPException(404, "there is no such backup")
    return store


@router.post("/store/{slug}/saved/{key}/restore")
def restore(request: Request, slug: str, key: str, confirm: str = Form("")):
    _backup(request, slug, key)
    if confirm != "yes":
        raise HTTPException(400, "confirm the restore first")
    return _start(request, slug, "restore", lambda store, control: saved.restore_backup(store, key))


@router.post("/store/{slug}/saved/{key}/delete")
def delete(request: Request, slug: str, key: str, confirm: str = Form("")):
    store = _backup(request, slug, key)
    if confirm != "yes":
        raise HTTPException(400, "confirm the deletion first")
    if (running := request.app.state.jobs.running(slug)) is not None:
        return _home(slug, problem=_busy_text(running.stage))
    return _home(slug, notice=f"Deleted: {saved.delete_backup(store, key)}.")


@router.get("/store/{slug}/saved/{key}/download")
def download_backup(request: Request, slug: str, key: str):
    store = _backup(request, slug, key)
    folder = Path(tempfile.mkdtemp(prefix="living-evidence-"))
    try:
        path = saved.package_backup(store, key, folder)
    except (RuntimeError, OSError, ValueError) as exc:
        shutil.rmtree(folder, ignore_errors=True)
        return _home(slug, problem=f"This backup could not be packed: {exc}")
    return FileResponse(path, filename=path.name, media_type="application/zip",
                        background=BackgroundTask(shutil.rmtree, folder, ignore_errors=True))


# --- shared packages ----------------------------------------------------------------

@router.get("/checkpoint-bundles/{name}/download")
def download_package(request: Request, name: str):
    path = _package(request, name)
    return FileResponse(path, filename=path.name, media_type="application/zip")


@router.post("/checkpoint-bundles/{name}/show")
def show_package(request: Request, name: str, slug: str = Form("")):
    if request.app.state.show_file is None:
        raise HTTPException(404, "files can be shown only on the computer the app runs on")
    request.app.state.show_file(_package(request, name))
    return _back(request, slug)


@router.post("/checkpoint-bundles/{name}/delete")
def delete_package(request: Request, name: str, slug: str = Form(""), confirm: str = Form("")):
    path = _package(request, name)
    if confirm != "yes":
        raise HTTPException(400, "confirm the deletion first")
    title = saved.package_facts(path)["name"]
    path.unlink()
    return _back(request, slug, notice=f"Deleted: {title}.")


def _taken(request: Request) -> set[str]:
    """The addresses of the projects there are, by folder and by name."""
    taken = set()
    for folder in stores_root(request).iterdir():
        if folder.is_dir():
            taken.add(_slug_base(folder.name))
            try:
                taken.add(_slug_base(load_state(folder).project_name or folder.name))
            except (OSError, ValueError):
                pass
    return taken


def _free_name(name: str, taken: set[str]) -> str:
    free, number = name, 2
    while _slug_base(free) in taken:
        free, number = f"{name} ({number})", number + 1
    return free


def _receive(request: Request, file: UploadFile) -> tuple[Path, bool]:
    """Store an uploaded package under a free name; False when the same file was there already."""
    name = Path((file.filename or "").replace("\\", "/")).name
    if not name.endswith(BUNDLE_EXTENSION) or name.startswith("."):
        raise saved.SavedError(f"Choose a shared package: its name ends in {BUNDLE_EXTENSION}.")
    folder = _folder(request)
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=folder, prefix=".upload-", delete=False) as part:
        shutil.copyfileobj(file.file, part, 1024 * 1024)
    arrived, there = Path(part.name), folder / name
    if there.is_file() and _hash_file(there) == _hash_file(arrived):
        arrived.unlink()
        return there, False
    target = saved.free_path(folder, name)
    arrived.rename(target)
    target.chmod(0o644)
    return target, True


@router.get("/checkpoint-bundles/import")
def open_page(request: Request):
    return request.app.state.templates.TemplateResponse(request, "open_shared.html", _open_form(request))


@router.post("/checkpoint-bundles/open")
def open_package(request: Request, bundle_name: str = Form(""), project_name: str = Form(""),
                 slug: str = Form(""), file: UploadFile | None = File(None)):
    uploaded = file is not None and bool(file.filename)
    kept_upload = None
    try:
        if uploaded:
            path, new = _receive(request, file)
            kept_upload = path if new else None
        elif bundle_name:
            path = _package(request, bundle_name)
        else:
            raise saved.SavedError("Choose a package, or upload one.")
        facts = saved.package_facts(path)
        name = " ".join(project_name.split())[:120] or (
            "" if facts["unreadable"] else _free_name(facts["project"], _taken(request)))
        if not facts["unreadable"] and _slug_base(name) in _taken(request):
            kept_upload = None                      # a good file: keep it for another try
            raise saved.SavedError("A project with this name already exists. Choose another name.")
        address = _slug_base(name)
        try:
            import_checkpoint_bundle(path, stores_root(request).resolve() / address, project_name=name)
        except (CheckpointImportError, CheckpointBundleError) as exc:
            raise saved.SavedError(saved.why_not_opened(exc.inspection.issues)) from exc
    except (saved.SavedError, OSError, ValueError) as exc:
        if kept_upload is not None:
            kept_upload.unlink(missing_ok=True)
        form = {"open_problem": str(exc), "new_name": project_name,
                "chosen": "" if uploaded else bundle_name}
        if slug and state_path(request.app.state.stores_root / slug).exists():
            return _render(request, slug, status_code=409, **form)
        return request.app.state.templates.TemplateResponse(
            request, "open_shared.html", _open_form(request, **form), status_code=409)
    notice = f"“{facts['name']}” is open as a new project. No model was called."
    project = f"/store/{quote(address)}"
    if _has_reader_view(stores_root(request).resolve() / address):
        return RedirectResponse(f"{project}/dashboard/view?app={project}&notice={quote(notice)}", status_code=303)
    return RedirectResponse(f"{project}?notice={quote(notice)}", status_code=303)


def _has_reader_view(store: Path) -> bool:
    """Whether the project has a dashboard to open on. One made by an earlier version has no
    way back to the project's steps, so it is drawn again from the saved question groups."""
    from living_evidence.tools.dashboard import build
    page = store / "dashboard.html"
    try:
        if page.is_file() and 'id="workflow"' in page.read_text(encoding="utf-8"):
            return True
        if not (store / "synthesis" / "synthesis.json").is_file():
            return False
        build.build_dashboard(store)
        return True
    except (OSError, ValueError, KeyError):
        return False
