"""Live progress for long pipeline phases: a human stderr line + an atomic
<store>/.progress.json heartbeat a `status` can poll mid-run. Progress NEVER
breaks a run — the emitter swallows its own I/O errors.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable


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
    if event.get("stage"):
        sub = f" {event.get('sub_i')}/{event['sub_n']}" if event.get("sub_n") else ""
        line += f" [{event['stage']}{sub}]"
    if event.get("detail"):
        line += f" {event['detail']}"
    if event.get("outcome"):
        line += f" => {event['outcome']}"
    return line


def _pct(i, n) -> int | None:
    return round(100 * i / n) if isinstance(i, int) and isinstance(n, int) and n else None


def _atomic_write(path: Path, frame: dict) -> None:
    tmp = path.parent / (path.name + ".tmp")
    tmp.write_text(json.dumps(frame, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def make_emitter(store_dir, *, quiet: bool = False,
                 now: Callable[[], str] = _utc_now) -> Callable[[dict], None]:
    """Return on_progress(event) that writes a human stderr line (unless quiet)
    and atomically rewrites <store>/.progress.json with the latest event plus a
    recent ring (cap 8), pct, and updated timestamp. All I/O errors swallowed."""
    path = Path(store_dir) / ".progress.json"
    recent: list[str] = []
    # item -> final outcome, for events that carry one. Lets a UI show per-item
    # status from this heartbeat alone, without reading files the run is writing.
    outcomes: dict[str, str] = {}

    def on_progress(event: dict) -> None:
        try:
            if event.get("outcome") and event.get("item"):
                outcomes[str(event["item"])] = str(event["outcome"])
            line = _human(event)
            recent.append(line)
            del recent[:-8]
            if not quiet:
                print(line, file=sys.stderr, flush=True)
            i, n = event.get("i"), event.get("n")
            sub_i, sub_n = event.get("sub_i"), event.get("sub_n")
            # `stage` + `sub_i`/`sub_n` are an optional inner counter for items
            # that take many calls (one paper = chunks x models + per-claim checks).
            _atomic_write(path, {
                "phase": event.get("phase"), "stage": event.get("stage"),
                "i": i, "n": n, "item": event.get("item"), "detail": event.get("detail"),
                "pct": _pct(i, n), "sub_i": sub_i, "sub_n": sub_n,
                "sub_pct": _pct(sub_i, sub_n),
                "outcomes": dict(outcomes),
                "updated": now(), "done": False, "recent": list(recent)})
        except (OSError, ValueError, TypeError):
            pass

    return on_progress


def finalize_progress(store_dir, phase: str, *, now: Callable[[], str] = _utc_now) -> None:
    """Write a terminal done:true frame so a post-run poll reads 'done'."""
    try:
        _atomic_write(Path(store_dir) / ".progress.json",
                      {"phase": phase, "done": True, "updated": now()})
    except (OSError, ValueError, TypeError):
        pass
