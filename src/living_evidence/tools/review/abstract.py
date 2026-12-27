"""A person's notes on the abstract check: which studies were looked at, and which to
flag on the dashboard. Kept beside the other review decisions in reviews/<slug>.json,
by the study's PMID or DOI, so they survive a new check and a new extraction."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from living_evidence.tools.review.identity import study_content_key
from living_evidence.tools.review.reviews_io import reviews_path
from living_evidence.tools.schema.mdio import read_node

SECTION = "abstract_checks"


def review_key(study) -> str:
    return study_content_key(study.identifiers or {}) or study.study_id


def _read(store: Path) -> dict:
    path = reviews_path(store, store.name)
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))      # a corrupt file is not overwritten
    return data if isinstance(data, dict) else {}


def load_abstract_reviews(store_dir) -> dict[str, dict]:
    try:
        section = _read(Path(store_dir)).get(SECTION)
    except (OSError, ValueError):
        return {}
    return dict(section) if isinstance(section, dict) else {}


def record_abstract_review(store_dir, study_id: str, *, reviewed: bool | None = None,
                           flagged: bool | None = None, note: str | None = None,
                           now: str | None = None) -> dict:
    """Set what is given and keep the rest; an entry neither reviewed nor flagged is
    removed. Records the verdict the person was looking at."""
    from living_evidence.tools.fidelity.run import load_rows
    store = Path(store_dir)
    path = store / "studies" / f"{study_id}.json"
    if "/" in study_id or not path.is_file():
        raise ValueError(f"no such study in this project: {study_id}")
    key = review_key(read_node(path))
    data = _read(store)
    section = dict(data.get(SECTION) or {})
    entry = dict(section.get(key) or {})
    for name, value in (("reviewed", reviewed), ("flagged", flagged)):
        if value is not None:
            entry[name] = value
    if note is not None:
        entry["note"] = note.strip()
    if reviewed or flagged or note is not None:
        entry["verdict"] = next((row.get("verdict") for row in load_rows(store)
                                 if row.get("study_id") == study_id), None)
        entry["at"] = now or datetime.now(timezone.utc).isoformat()
    if entry.get("reviewed") or entry.get("flagged"):
        section[key] = entry
    else:
        section.pop(key, None)
        entry = {}
    data[SECTION] = section
    target = reviews_path(store, store.name)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(target)
    return {"study_id": study_id, "reviewed": bool(entry.get("reviewed")),
            "flagged": bool(entry.get("flagged")), "note": entry.get("note", "")}
