"""Per-study Extract status for display: which accepted studies are extracted,
ready to extract, blocked on full text, or currently being worked on.

Read-only. Derived from the store itself (study nodes + the full-text index)
plus the last *completed* extract run's result.json, which is the only record
of which studies had no obtainable full text. A run killed mid-way never
writes result.json, so it cannot mask the last finished run.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from living_evidence.tools.pipeline.extract_run import (
    fulltext_source_expected, needs_reextract,
)
from living_evidence.tools.schema.mdio import read_node

# Display order: active work first, then what needs a human, then the rest.
STATUSES = ("in_progress", "needs_fulltext", "fulltext_error", "fulltext_ready",
            "pending", "partial", "extracted")


def _last_extract_result(store: Path) -> dict[str, Any]:
    runs = store / "_audit" / "runs"
    if not runs.is_dir():
        return {}
    # run ids are extract-<UTC stamp>-<hex>, so name order is time order
    for run_dir in sorted(runs.glob("extract-*"), reverse=True):
        result = run_dir / "result.json"
        if not result.is_file():
            continue
        try:
            value = json.loads(result.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(value, dict):
            return value
    return {}


def _ids(entries: Any) -> set[str]:
    return {e["study_id"] for e in entries or [] if isinstance(e, dict) and e.get("study_id")}


def _status(study, *, has_fulltext: bool, needs: set[str], errors: set[str],
            current_study_id: str | None) -> str:
    if study.study_id == current_study_id:
        return "in_progress"
    if study.claims and not needs_reextract(study, has_fulltext=True):
        return "extracted"
    coverage = study.extraction_coverage
    if study.claims and isinstance(coverage, dict) and coverage.get("coverage_status") == "partial":
        return "partial"
    if has_fulltext:
        return "fulltext_ready"
    if study.study_id in errors:
        return "fulltext_error"
    if study.study_id in needs:
        return "needs_fulltext"
    return "pending"


def extract_status(store_dir: str | Path, *, current_study_id: str | None = None) -> dict:
    """Return {"rows": [...], "counts": {status: n, "total": n}, "last_run_id"}.

    `current_study_id` (the study a live run is on) is reported as in_progress.
    """
    store = Path(store_dir)
    fulltext_dir = store / "fulltext"
    last = _last_extract_result(store)
    needs, errors = _ids(last.get("needs_fulltext")), _ids(last.get("fulltext_errors"))
    rows = []
    for path in sorted((store / "studies").glob("s_*.json")):
        try:
            study = read_node(path)
        except (ValueError, OSError):
            continue
        has_fulltext = fulltext_dir.is_dir() and fulltext_source_expected(fulltext_dir, study.study_id)
        rows.append({
            "study_id": study.study_id, "title": study.title or "(untitled)",
            "pmid": study.identifiers.get("pmid"), "doi": study.identifiers.get("doi"),
            "status": _status(study, has_fulltext=has_fulltext, needs=needs, errors=errors,
                              current_study_id=current_study_id),
            "claims": len(study.claims), "has_fulltext": has_fulltext,
        })
    rows.sort(key=lambda r: STATUSES.index(r["status"]))
    counts = {s: 0 for s in STATUSES}
    for row in rows:
        counts[row["status"]] += 1
    counts["total"] = len(rows)
    return {"rows": rows, "counts": counts, "last_run_id": last.get("run_id")}
