"""Persist the latest source check for each study without losing other runs.

The status map is a materialized view; immutable acquisition/extraction receipts
remain the audit history. A file lock protects read/merge/replace across workers.
"""
from __future__ import annotations

from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
from uuid import uuid4


def _read_object(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise OSError(f"fulltext status cannot read {path.name}: {exc}") from exc
    if not isinstance(value, dict):
        raise OSError(f"fulltext status {path.name} must contain an object")
    return value


def _checked_at(record: dict) -> datetime:
    value = record.get("checked_at")
    if not isinstance(value, str):
        return datetime.min.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise OSError("fulltext status contains an invalid checked_at") from exc
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


def _load_studies(fulltext_dir: Path) -> dict:
    path = fulltext_dir / "status.json"
    if path.exists():
        saved = _read_object(path)
        if saved.get("schema_version") != 1 or not isinstance(saved.get("studies"), dict):
            raise OSError("fulltext status has an unsupported schema")
        if any(not isinstance(record, dict) or record.get("study_id") != sid
               for sid, record in saved["studies"].items()):
            raise OSError("fulltext status contains an invalid study record")
        return saved["studies"]
    # Migrate the last pre-map receipt before a selected-study run replaces it.
    legacy = fulltext_dir / "acquisition.json"
    if not legacy.exists():
        return {}
    receipt = _read_object(legacy)
    fallback_time = datetime.fromtimestamp(legacy.stat().st_mtime, timezone.utc).isoformat()
    rows = [*(receipt.get("fulltext_resolutions") or []),
            *(receipt.get("needs_fulltext") or []),
            *(receipt.get("fulltext_errors") or [])]
    studies = {}
    for record in rows:
        if isinstance(record, dict) and isinstance(record.get("study_id"), str):
            studies.setdefault(record["study_id"], {
                "extraction_allowed": False, **record,
                "checked_at": record.get("checked_at") or fallback_time,
                "checked_run_id": record.get("checked_run_id") or receipt.get("run_id"),
            })
    return studies


def update_fulltext_status(fulltext_dir: str | Path, records: list[dict]) -> dict:
    """Merge completed source checks, ignoring an older update for the same study.

    Corrupt saved status is reported rather than silently discarded. Records for
    studies absent from this batch are retained, including unsuccessful checks.
    """
    directory = Path(fulltext_dir)
    directory.mkdir(parents=True, exist_ok=True)
    for record in records:
        if not isinstance(record.get("study_id"), str) or not record.get("checked_at"):
            raise ValueError("source status requires study_id and checked_at")
        _checked_at(record)
    with (directory / ".status.lock").open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        temporary = directory / f".status-{uuid4().hex}.tmp"
        try:
            studies = _load_studies(directory)
            for record in records:
                sid = record["study_id"]
                if sid not in studies or _checked_at(record) >= _checked_at(studies[sid]):
                    studies[sid] = record
            result = {"schema_version": 1,
                      "updated_at": datetime.now(timezone.utc).isoformat(),
                      "studies": studies}
            with temporary.open("w", encoding="utf-8") as output:
                json.dump(result, output, ensure_ascii=False, indent=2)
                output.write("\n")
                output.flush()
                os.fsync(output.fileno())
            temporary.replace(directory / "status.json")
            return result
        finally:
            temporary.unlink(missing_ok=True)
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
