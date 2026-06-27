"""Ingest dropped PDFs: convert, match to study_id, write fulltext/<id>.txt.

Scans fulltext/ingest/*.pdf (top-level only — processed/ sits one level down and
is never scanned). Matched PDFs move to fulltext/ingest/processed/<study_id>.pdf;
unmatched / ambiguous / errored PDFs stay in ingest/. Only ever writes a .txt, so
a PMC .xml still wins at read time. Per-PDF errors never abort the batch.
"""
from __future__ import annotations

import shutil
from pathlib import Path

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

    for pdf in sorted(ingest.glob("*.pdf")):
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
        if m.study_id in done:
            result["ambiguous"].append(
                {"pdf": pdf.name, "candidates": [m.study_id], "reason": "duplicate"})
            continue

        done.add(m.study_id)
        result["matched"].append(
            {"pdf": pdf.name, "study_id": m.study_id, "method": m.method,
             "score": round(m.score, 3)})
        if not dry_run:
            (fulltext / f"{m.study_id}.txt").write_text(text, encoding="utf-8")
            processed.mkdir(parents=True, exist_ok=True)
            shutil.move(str(pdf), str(processed / f"{m.study_id}.pdf"))

    return result
