"""Live progress for long pipeline phases: a human stderr line + an atomic
<store>/.progress.json heartbeat a `status` can poll mid-run. Progress NEVER
breaks a run — the emitter swallows its own I/O errors.
"""
from __future__ import annotations

import json
import os
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable


_writing = threading.Lock()                    # one line and one file at a time


def _noop(event: dict) -> None:
    """Default progress callback: does nothing."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _human(event: dict) -> str:
    phase = event.get("phase", "?")
    i, n = event.get("i"), event.get("n")
    line = f"{phase}: {i}/{n}" if n else f"{phase}: {i}"
    if event.get("item"):
        line += f" — {event['item']}"
    if event.get("detail"):
        line += f" {event['detail']}"
    return line


def _atomic_write(path: Path, frame: dict) -> None:
    tmp = path.parent / (path.name + ".tmp")
    tmp.write_text(json.dumps(frame, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def make_emitter(store_dir, *, quiet: bool = False,
                 now: Callable[[], str] = _utc_now) -> Callable[[dict], None]:
    """Return on_progress(event) that writes a human stderr line (unless quiet)
    and atomically rewrites <store>/.progress.json with the latest event plus a
    recent ring (cap 8), pct, and updated timestamp. All I/O errors swallowed.
    Safe to call from several threads."""
    path = Path(store_dir) / ".progress.json"
    recent: list[str] = []

    def on_progress(event: dict) -> None:
        try:
            line = _human(event)
            i, n = event.get("i"), event.get("n")
            pct = (round(100 * i / n)
                   if isinstance(i, int) and isinstance(n, int) and n else None)
            with _writing:
                recent.append(line)
                del recent[:-8]
                if not quiet:
                    print(line, file=sys.stderr, flush=True)
                _atomic_write(path, {
                    "phase": event.get("phase"), "i": i, "n": n,
                    "item": event.get("item"), "detail": event.get("detail"),
                    "pct": pct, "updated": now(), "done": False, "recent": list(recent)})
        except (OSError, ValueError, TypeError):
            pass

    return on_progress


def finalize_progress(store_dir, phase: str, *, now: Callable[[], str] = _utc_now) -> None:
    """Write a terminal done:true frame so a post-run poll reads 'done'."""
    try:
        with _writing:
            _atomic_write(Path(store_dir) / ".progress.json",
                          {"phase": phase, "done": True, "updated": now()})
    except (OSError, ValueError, TypeError):
        pass
