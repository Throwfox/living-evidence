"""P5 refresh orchestrator: one incremental pass over the whole pipeline.

Deterministic glue with INJECTED stage callables (so it is testable offline; the
CLI wires the real find/extract/analysis stages). Reads the per-source watermark
to drive an incremental find, advances the watermark after a successful pull, and
runs the downstream stages in order — hard stages (find/extract) stop the chain
on error, independent analysis stages are wrapped and collected.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from living_evidence.tools.state.io import state_path, load_state, save_state
from living_evidence.tools.state.ledger import record_watermark
from living_evidence.tools.progress import _noop


def run_refresh(store_dir, *, now: str,
                find_fn: Callable[[str | None], dict],
                tail_stages: list[tuple[str, Callable[[], dict], bool]],
                source: str = "pubmed",
                since: str | None = None,
                full: bool = False,
                on_progress: Callable = _noop) -> dict:
    """Run an incremental refresh.

    - `find_fn(mindate)` runs FIND with the resolved incremental mindate (None =
      full pull). It is the one hard stage that gates the rest.
    - `tail_stages` is an ordered list of `(name, fn, hard)`; each `fn()` returns
      a result dict. A stage that raises is recorded `{"error": ...}`; if it is
      `hard` (e.g. extract) the chain stops, else the tail continues.
    - The effective mindate = None if `full`, else `since` override, else the
      stored watermark for `source`. After a find that screened every record it
      found, the watermark is advanced to today's date (from `now`) and persisted
      before the tail runs.
    """
    store = Path(store_dir)
    has_state = state_path(store).exists()
    state = load_state(store) if has_state else None
    mindate = None if full else (since or (state.watermarks.get(source) if state else None))

    results: dict[str, dict] = {}
    total = 1 + len(tail_stages)
    on_progress({"phase": "refresh", "i": 1, "n": total, "item": "find"})
    try:
        results["find"] = find_fn(mindate)
    except Exception as exc:                       # find is hard: stop the chain
        results["find"] = {"error": f"{type(exc).__name__}: {exc}"}
        wm = dict(state.watermarks) if state else {}
        return {"stages": results, "watermark": wm, "mindate": mindate}

    # Advance + persist the watermark before the tail stages do their own state
    # I/O (each tail stage records its own ledger phase), so we never clobber them.
    # RELOAD first: find_fn may have recorded the find phase to disk, and the
    # top-of-function `state` predates that write — mutating+saving it here would
    # wipe the find phase. Reload picks up find_fn's write, then layer on the wm.
    # A pull that left records unscreened (--retmax) does not move the date: the
    # next refresh would start after them and never screen them.
    if has_state and not results["find"].get("unscreened"):
        state = load_state(store)
        record_watermark(state, source, now[:10], now=now)
        save_state(state, store)

    for _idx, (name, fn, hard) in enumerate(tail_stages, 2):
        on_progress({"phase": "refresh", "i": _idx, "n": total, "item": name})
        try:
            results[name] = fn()
        except Exception as exc:
            results[name] = {"error": f"{type(exc).__name__}: {exc}"}
            if hard:
                break

    final_wm = load_state(store).watermarks if state_path(store).exists() else {}
    return {"stages": results, "watermark": dict(final_wm), "mindate": mindate}
