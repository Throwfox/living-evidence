"""Ingest dropped PDFs: convert, match, and register an immutable text version.

Scans fulltext/ingest/*.pdf (top-level only — processed/ sits one level down and
is never scanned). Matched PDFs move to fulltext/ingest/processed/<study_id>.pdf;
unmatched / ambiguous / errored PDFs stay in ingest/. The converted text is
hash-addressed under fulltext/versions/ and registered in fulltext/index.json,
so extraction rechecks it as an automated source. Per-PDF errors never abort
the batch.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from uuid import uuid4

from living_evidence.tools.audit import write_artifact
from living_evidence.tools.ingest.match import match_study
from living_evidence.tools.ingest.pdf import IngestError
from living_evidence.tools.ingest.pdf import pdf_to_text as _default_pdf_to_text
from living_evidence.tools.schema.mdio import read_node


def _load_studies(store: Path):
    out = []
    for f in sorted((store / "studies").glob("s_*.json")):
        s = read_node(f)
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


def run_ingest(store_dir, *, pdf_to_text=_default_pdf_to_text, dry_run: bool = False) -> dict:
    store = Path(store_dir)
    ingest = store / "fulltext" / "ingest"
    result: dict = {"matched": [], "unmatched": [], "ambiguous": [], "errors": []}
    if not ingest.is_dir():
        result["note"] = "no fulltext/ingest/ directory"
        return result

    studies = _load_studies(store)
    fulltext = store / "fulltext"
    processed = ingest / "processed"
    done: set[str] = set()
    try:
        index = _load_index(fulltext)
    except (OSError, ValueError) as exc:
        result["errors"].append({
            "pdf": None, "error": f"fulltext-index-unreadable: {exc}"})
        return result

    pdfs = sorted(
        path for path in ingest.iterdir()
        if path.is_file() and path.suffix.lower() == ".pdf")
    for pdf in pdfs:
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
        if m.method == "title":
            # A fuzzy title is useful as a human suggestion, but is not an exact
            # article mapping and must never become extractor input by itself.
            result["ambiguous"].append(
                {"pdf": pdf.name, "candidates": [m.study_id],
                 "reason": "title_only_requires_confirmation",
                 "score": round(m.score, 3)})
            continue
        if m.study_id in done:
            result["ambiguous"].append(
                {"pdf": pdf.name, "candidates": [m.study_id], "reason": "duplicate"})
            continue

        legacy_targets = [
            fulltext / f"{m.study_id}{suffix}"
            for suffix in (".xml", ".txt", ".md", ".pdf")
        ]
        processed_target = processed / f"{m.study_id}.pdf"
        if (any(path.exists() for path in legacy_targets) or
                processed_target.exists() or m.study_id in index):
            result["ambiguous"].append(
                {"pdf": pdf.name, "candidates": [m.study_id],
                 "reason": "existing_fulltext_requires_resolution"})
            continue

        matched = {"pdf": pdf.name, "study_id": m.study_id, "method": m.method,
                   "score": round(m.score, 3)}
        if dry_run:
            done.add(m.study_id)
            result["matched"].append(matched)
        else:
            raw_text = text.encode("utf-8")
            digest = hashlib.sha256(raw_text).hexdigest()
            version = fulltext / "versions" / m.study_id / f"upload-{digest}.txt"
            version_created = False
            try:
                source_digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
                next_index = {**index, m.study_id: {
                    "active_path": version.relative_to(fulltext).as_posix(),
                    "sha256": digest,
                    "source": "manual_pdf_ingest",
                    "source_path": processed_target.relative_to(fulltext).as_posix(),
                    "source_filename": pdf.name,
                    "source_sha256": source_digest,
                    "identity_match": {"method": m.method, "score": round(m.score, 3)},
                    "extraction_pending": True,
                }}
                version.parent.mkdir(parents=True, exist_ok=True)
                if version.exists() and version.read_bytes() != raw_text:
                    raise OSError("hash-addressed full-text version collision")
                if not version.exists():
                    version.write_bytes(raw_text)
                    version_created = True
                processed.mkdir(parents=True, exist_ok=True)
                shutil.move(str(pdf), str(processed_target))
                _write_index(fulltext, next_index)
            except OSError as exc:
                if processed_target.exists() and not pdf.exists():
                    try:
                        shutil.move(str(processed_target), str(pdf))
                    except OSError:
                        pass
                if version_created:
                    version.unlink(missing_ok=True)
                result["errors"].append({"pdf": pdf.name,
                                         "error": f"persist-failed: {exc}"})
                continue
            index = next_index
            done.add(m.study_id)
            result["matched"].append(matched)

    return result
