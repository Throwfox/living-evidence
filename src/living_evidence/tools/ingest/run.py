"""Ingest dropped PDFs: convert, match, and register an immutable text version.

Scans fulltext/ingest/*.pdf (top-level only — processed/ sits one level down and
is never scanned). Matched PDFs move to fulltext/ingest/processed/<study_id>.pdf;
unmatched / ambiguous / errored PDFs stay in ingest/ until a person files them
(`file_pdf`) or takes them away (`remove_pdf`). The converted text is
hash-addressed under fulltext/versions/ and registered in fulltext/index.json,
so extraction rechecks it as an automated source, unless a person confirmed it:
then the index entry's `identity_match` says `confirmed`. Per-PDF errors never
abort the batch.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from uuid import uuid4

from living_evidence.tools.audit import write_artifact
from living_evidence.tools.file_memory import content_digest, shared_node
from living_evidence.tools.ingest.match import match_study, other_dois
from living_evidence.tools.ingest.pdf import IngestError
from living_evidence.tools.ingest.pdf import pdf_to_text as _default_pdf_to_text

TITLE_ONLY = "title_only_requires_confirmation"
DUPLICATE = "duplicate"
HAS_FULLTEXT = "existing_fulltext_requires_resolution"


class NotFiled(ValueError):
    """Why a PDF could not be filed for the study a person named."""


def _load_studies(store: Path):
    out = []
    for f in sorted((store / "studies").glob("s_*.json")):
        s = shared_node(f)
        out.append((s.study_id, dict(s.identifiers or {}), s.title or ""))
    return out


def _load_index(fulltext: Path) -> dict:
    path = fulltext / "index.json"
    if not path.exists():
        return {}
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("fulltext/index.json root must be an object")
    return value


def _write_index(fulltext: Path, index: dict) -> None:
    """Replace the active-source index atomically."""
    target = fulltext / "index.json"
    temporary = fulltext / f".index-{uuid4().hex}.tmp"
    try:
        write_artifact(temporary, index)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


# ---- the PDFs that wait -------------------------------------------------------------------

def waiting_files(store_dir) -> list[Path]:
    """The PDFs added to the project and not filed to a study."""
    ingest = Path(store_dir) / "fulltext" / "ingest"
    if not ingest.is_dir():
        return []
    return sorted(path for path in ingest.iterdir() if path.is_file() and path.suffix.lower() == ".pdf")


def _waiting_file(store_dir, name: str) -> Path | None:
    return next((path for path in waiting_files(store_dir) if path.name == name), None)


def save_unique(directory: Path, filename: str, raw: bytes) -> Path:
    """Save a file under its own name, or with a number when that name is taken."""
    name = Path(filename).name
    candidate = directory / name
    counter = 1
    while True:
        try:
            with candidate.open("xb") as stream:
                stream.write(raw)
            return candidate
        except FileExistsError:
            candidate = directory / f"{Path(name).stem}-{counter}{Path(name).suffix}"
            counter += 1


def add_pdf(store_dir, filename: str, raw: bytes) -> str | None:
    """Keep a PDF in the project, to be filed. Its name there; None for a file that is not a
    PDF, such as a sign-in page saved in its place. The same file twice is kept once."""
    if b"%PDF" not in raw[:1024]:
        return None
    digest = hashlib.sha256(raw).digest()
    for path in waiting_files(store_dir):
        if path.stat().st_size == len(raw) and content_digest(path) == digest:
            return path.name
    ingest = Path(store_dir) / "fulltext" / "ingest"
    ingest.mkdir(parents=True, exist_ok=True)
    name = Path(filename).name
    return save_unique(ingest, name if Path(name).suffix.lower() == ".pdf" else f"{name}.pdf", raw).name


def remove_pdf(store_dir, name: str) -> bool:
    """Delete the project's copy of a PDF that waits. False when there is none of that name."""
    path = _waiting_file(store_dir, name)
    if path is None:
        return False
    path.unlink(missing_ok=True)
    return True


# ---- filing -------------------------------------------------------------------------------

def _has_fulltext(store: Path, study_id: str, index: dict) -> bool:
    """Whether a study has a full text, which is never replaced. An uploaded or fetched one
    that can no longer be read does not count: its study is listed as missing."""
    from living_evidence.tools.pipeline.extract_run import local_fulltext_path
    fulltext = store / "fulltext"
    if any((fulltext / f"{study_id}{suffix}").exists() for suffix in (".xml", ".txt", ".md", ".pdf")):
        return True
    if study_id not in index:
        return (fulltext / "ingest" / "processed" / f"{study_id}.pdf").exists()
    return local_fulltext_path(fulltext, study_id, study=shared_node(store / "studies" / f"{study_id}.json")) is not None


def _file(store: Path, index: dict, pdf: Path, text: str, study_id: str, match: dict) -> dict:
    """Make a PDF the study's full text: its text becomes the active version, and the PDF moves
    to processed/. Returns the new index. On an OSError everything is as it was."""
    fulltext = store / "fulltext"
    processed = fulltext / "ingest" / "processed"
    target = processed / f"{study_id}.pdf"
    raw_text = text.encode("utf-8")
    digest = hashlib.sha256(raw_text).hexdigest()
    version = fulltext / "versions" / study_id / f"upload-{digest}.txt"
    created, set_aside = False, None
    try:
        next_index = {**index, study_id: {
            "active_path": version.relative_to(fulltext).as_posix(),
            "sha256": digest,
            "source": "manual_pdf_ingest",
            "source_path": target.relative_to(fulltext).as_posix(),
            "source_filename": pdf.name,
            "source_sha256": hashlib.sha256(pdf.read_bytes()).hexdigest(),
            "identity_match": match,
            "extraction_pending": True,
        }}
        version.parent.mkdir(parents=True, exist_ok=True)
        if version.exists() and version.read_bytes() != raw_text:
            raise OSError("hash-addressed full-text version collision")
        if not version.exists():
            version.write_bytes(raw_text)
            created = True
        processed.mkdir(parents=True, exist_ok=True)
        if target.exists():                    # an earlier upload that can no longer be read
            old = hashlib.sha256(target.read_bytes()).hexdigest()[:8]
            set_aside = processed / f"{study_id}.replaced-{old}.pdf"
            target.replace(set_aside)
        shutil.move(str(pdf), str(target))
        _write_index(fulltext, next_index)
    except OSError:
        if target.exists() and not pdf.exists():
            try:
                shutil.move(str(target), str(pdf))
            except OSError:
                pass
        if set_aside is not None and set_aside.exists() and not target.exists():
            set_aside.replace(target)
        if created:
            version.unlink(missing_ok=True)
        raise
    return next_index


def run_ingest(store_dir, *, pdf_to_text=_default_pdf_to_text, dry_run: bool = False, on_progress=None) -> dict:
    """File every waiting PDF that prints the DOI or PMID of one study without full text.
    With `dry_run` nothing changes: the result says where each waiting PDF stands."""
    store = Path(store_dir)
    ingest = store / "fulltext" / "ingest"
    result: dict = {"matched": [], "unmatched": [], "ambiguous": [], "errors": []}
    if not ingest.is_dir():
        result["note"] = "no fulltext/ingest/ directory"
        return result

    studies = _load_studies(store)
    doi_of = {sid: ident.get("doi") for sid, ident, _ in studies}
    done: set[str] = set()
    try:
        index = _load_index(store / "fulltext")
    except (OSError, ValueError) as exc:
        result["errors"].append({
            "pdf": None, "error": f"fulltext-index-unreadable: {exc}"})
        return result

    pdfs = waiting_files(store)
    for number, pdf in enumerate(pdfs, 1):
        if on_progress is not None and on_progress(
                {"phase": "file_pdfs", "i": number, "n": len(pdfs), "detail": pdf.name}) is False:
            break                                # asked to stop: the rest waits
        try:
            text = pdf_to_text(pdf)
        except IngestError as exc:
            result["errors"].append({"pdf": pdf.name, "error": str(exc)})
            continue
        if not (text or "").strip():
            result["errors"].append({"pdf": pdf.name, "error": "empty-text"})
            continue

        m = match_study(text, studies)
        if m.study_id is None:
            if m.candidates:
                result["ambiguous"].append(
                    {"pdf": pdf.name, "candidates": [c[0] for c in m.candidates]})
            else:
                result["unmatched"].append(pdf.name)
            continue
        if m.study_id in done or _has_fulltext(store, m.study_id, index):
            result["ambiguous"].append(
                {"pdf": pdf.name, "candidates": [m.study_id],
                 "reason": DUPLICATE if m.study_id in done else HAS_FULLTEXT})
            continue
        score = round(m.score, 3)
        if m.method == "title":
            # A title is useful as a suggestion, but is not an exact article mapping and must
            # never become extractor input by itself: a published comment prints it too.
            others = other_dois(text, doi_of[m.study_id])
            result["ambiguous"].append(
                {"pdf": pdf.name, "candidates": [m.study_id], "reason": TITLE_ONLY, "score": score,
                 **({"other_dois": others} if others else {})})
            continue

        if not dry_run:
            try:
                index = _file(store, index, pdf, text, m.study_id, {"method": m.method, "score": score})
            except OSError as exc:
                result["errors"].append({"pdf": pdf.name,
                                         "error": f"persist-failed: {exc}"})
                continue
        done.add(m.study_id)
        result["matched"].append({"pdf": pdf.name, "study_id": m.study_id, "method": m.method, "score": score})

    return result


def file_pdf(store_dir, name: str, study_id: str, *, pdf_to_text=_default_pdf_to_text) -> dict:
    """File a waiting PDF to the study a person says it belongs to, whatever it prints.
    Raises NotFiled with the reason, and leaves the PDF waiting, when that cannot be done."""
    store = Path(store_dir)
    pdf, studies = _waiting_file(store, name), _load_studies(store)
    if pdf is None:
        raise NotFiled(f"{Path(name).name} is no longer waiting.")
    if study_id not in {sid for sid, _, _ in studies}:
        raise NotFiled("That study is not in this project.")
    try:
        index = _load_index(store / "fulltext")
        if _has_fulltext(store, study_id, index):
            raise NotFiled(f"{pdf.name} was not filed: the study already has full text.")
        text = pdf_to_text(pdf)
        if not (text or "").strip():
            raise NotFiled(f"{pdf.name} was not filed: it holds no text that can be read.")
        m = match_study(text, studies)
        method, score = (m.method, round(m.score, 3)) if m.study_id == study_id else ("person", 1.0)
        _file(store, index, pdf, text, study_id, {"method": method, "score": score, "confirmed": True})
    except NotFiled:
        raise
    except (IngestError, OSError, ValueError) as exc:
        raise NotFiled(f"{pdf.name} was not filed: {exc}") from exc
    return {"pdf": pdf.name, "study_id": study_id, "method": method, "score": score}
