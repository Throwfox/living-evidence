"""Small, dependency-free helpers for immutable, run-scoped audit artifacts."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def start_run(store_dir: str | Path, phase: str) -> tuple[str, Path]:
    """Create ``_audit/runs/<run_id>`` and return its stable id and path."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_id = f"{phase}-{stamp}-{uuid4().hex[:8]}"
    run_dir = Path(store_dir) / "_audit" / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    write_artifact(run_dir / "manifest.json", {
        "run_id": run_id, "phase": phase, "started_at": utc_now(),
    })
    return run_id, run_dir


def write_artifact(path: str | Path, value: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(value, indent=2, ensure_ascii=False, default=str) + "\n",
        encoding="utf-8",
    )


def text_reference(path: str | Path, text: str | None) -> dict[str, Any]:
    """Reference source text without duplicating a potentially sensitive paper."""
    raw = (text or "").encode("utf-8")
    return {
        "path": str(path),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "characters": len(text or ""),
    }
