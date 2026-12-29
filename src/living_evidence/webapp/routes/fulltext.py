"""Adding PDFs on the Full text page: many at once, or one for a study. Free: nothing is
extracted. Filing runs as a background run, so it never works at the same time as another step."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse

from living_evidence.tools.ingest import run as ingest
from living_evidence.tools.ingest.match import other_dois
from living_evidence.webapp import pipeline
from living_evidence.webapp.added_pdfs import LastUpload, called, read_text
from living_evidence.webapp.jobs import JobBusy
from living_evidence.webapp.pipeline import FILING
from living_evidence.webapp.routes.pipeline import _back, _config, _store, _study

PATIENCE_S = 8                           # then the page shows the progress instead
EXTRACT_NEXT = "Extract will include it after you confirm its estimate."

router = APIRouter()


def _run(request: Request, slug: str, store: Path, work: Callable[[Any], Any]):
    """Do `work(control)` as this project's run, and wait a while for it. The run, or raises JobBusy."""
    job = request.app.state.jobs.start(slug, FILING, store, work, cfg=_config(request), paid=False)
    job.thread.join(PATIENCE_S)
    return job


def _page(slug: str, notice: str | None = None) -> RedirectResponse:
    page = _back(slug, "fulltext", notice)
    page.headers["location"] += "#fulltext-pdfs" if notice is None else ""
    return page


def _for_one_study(store: Path, study, added: list[str], last: LastUpload) -> str:
    """A PDF uploaded for one study that did not find its own way: file it there, unless it
    prints another DOI. Then the page asks. What to say when it is another study's paper."""
    sid, said = study.study_id, ""
    for item in last.filed:
        if item["pdf"] in added and item["study_id"] != sid:
            said += (f"{item['pdf']} is the paper of {called(store, item['study_id'])['name']}, so it was filed there "
                     f"and not to {called(store, sid)['name']}. ")
    left = ingest.run_ingest(store, dry_run=True, pdf_to_text=read_text)
    open_to = {name: None for name in left["unmatched"]} | {
        item["pdf"]: item["candidates"] for item in left["ambiguous"] if item.get("reason") in (None, ingest.TITLE_ONLY)}
    for name in added:
        if name not in open_to or (open_to[name] and sid not in open_to[name]):
            continue
        others = other_dois(read_text(store / "fulltext" / "ingest" / name), (study.identifiers or {}).get("doi"))
        if others:
            last.chosen[name] = {"study_id": sid, "other_dois": others}
        else:
            last.filed.append(ingest.file_pdf(store, name, sid, pdf_to_text=read_text))
    return said.strip()


def _file_waiting(request: Request, slug: str, store: Path, last: LastUpload, added: list[str], study=None) -> RedirectResponse:
    def work(control):
        def report(event):
            if control.cancelled:
                return False                      # what was filed stays, the rest waits
            control.on_progress(event)
        last.filed += ingest.run_ingest(store, on_progress=report)["matched"]
        return _for_one_study(store, study, added, last) if study is not None and not control.cancelled else None
    try:
        job = _run(request, slug, store, work)
    except JobBusy as busy:
        many = len(added) != 1
        return _page(slug, f"{pipeline.run_title(busy.job.stage)} is running, so nothing is filed yet. "
                     + (f"Your {f'{len(added)} PDFs are' if many else 'PDF is'} kept below: file {'them' if many else 'it'} "
                        "when the run has finished." if added else "Try again when it has finished."))
    return _page(slug, job.result if job.done and isinstance(job.result, str) and job.result else None)


@router.post("/store/{slug}/step/fulltext/upload")
async def upload_pdfs(request: Request, slug: str, files: list[UploadFile] = File([]), study_id: str = Form("")):
    """Keep the PDFs, and file each to the study it names. `study_id`: uploaded for that study."""
    store = _store(request, slug)
    study = _study(store, study_id) if study_id else None
    added: list[str] = []
    not_pdfs: list[str] = []
    for upload in files:
        if upload.filename:
            name = await run_in_threadpool(ingest.add_pdf, store, upload.filename, await upload.read())
            if name is None:
                not_pdfs.append(Path(upload.filename).name)
            elif name not in added:
                added.append(name)
    if not added and not not_pdfs:
        return _back(slug, "fulltext", "Choose one or more PDF files first.")
    uploads = request.app.state.uploads
    last = LastUpload(not_pdfs=not_pdfs, chosen=uploads[slug].chosen if slug in uploads else {})
    uploads[slug] = last
    return await run_in_threadpool(_file_waiting, request, slug, store, last, added, study)


@router.post("/store/{slug}/step/fulltext/pdfs")
def decide_pdfs(request: Request, slug: str, action: str = Form(...), pdf: list[str] = Form([]), study_id: str = Form("")):
    """What a person does with PDFs that wait: file those that match, confirm one, or remove some."""
    store, uploads = _store(request, slug), request.app.state.uploads
    last = uploads.get(slug) or LastUpload()
    if action == "file":
        uploads[slug] = last = LastUpload(chosen=last.chosen)
        return _file_waiting(request, slug, store, last, [])
    if action == "remove":
        running = request.app.state.jobs.running(slug)
        if running is not None and running.stage == FILING:
            return _back(slug, "fulltext", "Wait until the PDFs are filed, then remove what is left.")
        gone = [name for name in pdf if ingest.remove_pdf(store, name)]
        return _page(slug, None if len(gone) != 1 else f"Removed {gone[0]} from this project.")
    if action != "confirm" or len(pdf) != 1:
        raise HTTPException(400, "Choose what to do with the PDF.")

    def work(control):
        try:
            return ingest.file_pdf(store, pdf[0], study_id, pdf_to_text=read_text)
        except ingest.NotFiled as why:
            return str(why)
    try:
        job = _run(request, slug, store, work)
    except JobBusy as busy:
        return _page(slug, f"{pipeline.run_title(busy.job.stage)} is running. Confirm the PDF when it has finished.")
    if not isinstance(job.result, dict):
        return _page(slug, job.result or job.error)
    if slug in uploads:
        last.filed.append(job.result)
    return _page(slug, f"Filed {job.result['pdf']} to {called(store, study_id)['name']}. {EXTRACT_NEXT}")
