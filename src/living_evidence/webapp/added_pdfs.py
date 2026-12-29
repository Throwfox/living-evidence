"""The PDFs added on the Full text page: what became of each. What waits is read from the
project itself, so nothing is lost when the app stops; only what the last upload filed is
kept in memory."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from living_evidence.tools.file_memory import remembered
from living_evidence.tools.ingest import run as ingest
from living_evidence.tools.ingest.pdf import pdf_to_text
from living_evidence.tools.step_summary import name
from living_evidence.webapp import step_results
from living_evidence.webapp.answers import answer


@dataclass
class LastUpload:
    filed: list[dict] = field(default_factory=list)          # {pdf, study_id}, with those confirmed since
    not_pdfs: list[str] = field(default_factory=list)
    # PDFs a person uploaded for one study although they print another DOI: {pdf: {study_id, other_dois}}
    chosen: dict[str, dict] = field(default_factory=dict)


def read_text(path: Path) -> str:
    return remembered(path, pdf_to_text, "pdf page text")


def called(store: Path, study_id: str) -> dict[str, Any]:
    """How the page names a study: first author, year and PMID, or its title without those."""
    study = step_results._result(store, "names").get(study_id) or {"study_id": study_id, "title": study_id}
    if not study.get("first_author"):
        study = {**study, "year": None}                 # "2024 (PMID 1)" names nobody
    known = study.get("first_author") or study.get("pmid")
    return {"study_id": study_id, "title": study["title"], "name": name(study) if known else f"“{study['title']}”"}


def _waiting(store: Path) -> dict[str, list[dict]]:
    found = ingest.run_ingest(store, dry_run=True, pdf_to_text=read_text)
    kinds: dict[str, list[dict]] = {kind: [] for kind in ("ready", "title", "several", "no_study", "has_fulltext", "unreadable")}
    for item in found["matched"]:
        kinds["ready"].append({"pdf": item["pdf"], "studies": [called(store, item["study_id"])]})
    for item in found["ambiguous"]:
        reason = item.get("reason")
        kind = "title" if reason == ingest.TITLE_ONLY else "has_fulltext" if reason else "several"
        kinds[kind].append({"pdf": item["pdf"], "studies": [called(store, sid) for sid in item["candidates"]],
                            "other_dois": item.get("other_dois") or []})
    kinds["no_study"] = [{"pdf": pdf} for pdf in found["unmatched"]]
    kinds["unreadable"] = [{"pdf": item["pdf"], "empty": item["error"] == "empty-text"} for item in found["errors"] if item["pdf"]]
    return kinds


def added_pdfs(store: Path, last: LastUpload | None) -> dict[str, Any] | None:
    """The summary of the PDFs added, or None when there is nothing to say."""
    waiting = {kind: list(rows) for kind, rows in answer(store, "added pdfs", lambda: _waiting(store)).items()}
    last, just_now = last or LastUpload(), last is not None
    waiting["chosen"] = []
    for kind in ("title", "several", "no_study"):
        for row in [row for row in waiting[kind] if row["pdf"] in last.chosen]:
            waiting[kind].remove(row)
            choice = last.chosen[row["pdf"]]
            waiting["chosen"].append({"pdf": row["pdf"], "studies": [called(store, choice["study_id"])], "other_dois": choice["other_dois"]})
    if not any(waiting.values()) and not (last.filed or last.not_pdfs):
        return None
    return {**waiting, "just_now": just_now, "not_pdfs": last.not_pdfs,
            "filed": [{"pdf": item["pdf"], "studies": [called(store, item["study_id"])]} for item in last.filed],
            "to_confirm": {s["study_id"] for kind in ("title", "chosen", "several") for row in waiting[kind] for s in row["studies"]}}
