"""Doing a step's work for several records, studies or terms at the same time.

How many is the step's `workers` setting. How many calls one server gets at once is not
decided here but where they are sent (`agent/model_call.py`), so it holds whatever the
number of workers.
"""
from __future__ import annotations

import threading
from collections.abc import Callable, Iterable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import copy_context
from typing import Any, TypeVar

from living_evidence.tools.config import is_count
from living_evidence.tools.cost.meter import active_meter

Item, Result = TypeVar("Item"), TypeVar("Result")

# Step -> the settings block that holds its `workers`, and the number without the setting.
# The two term steps have always worked on eight at a time.
WORKERS: dict[str, tuple[tuple[str, ...], int]] = {
    "find": (("relevance_judge",), 1), "extract": (("extract",), 1), "fidelity": (("fidelity_judge",), 1),
    "code": (("synthesis", "code"), 8), "label": (("synthesis", "label"), 8)}


def _setting(cfg: Mapping[str, Any] | None, block: tuple[str, ...], default: int) -> Any:
    found: Any = cfg or {}
    for name in block:
        found = found.get(name) if isinstance(found, Mapping) else None
    return found.get("workers", default) if isinstance(found, Mapping) else default


def workers_in(cfg: Mapping[str, Any] | None, step: str) -> int:
    """How many records, studies or terms this step works on at the same time."""
    block, default = WORKERS[step]
    asked = _setting(cfg, block, default)
    return asked if is_count(asked) else 1


def workers_problems(cfg: Mapping[str, Any] | None) -> list[str]:
    return [f"{'.'.join(block)}.workers must be a whole number, 1 or more; 1 is used"
            for block, default in WORKERS.values() if not is_count(_setting(cfg, block, default))]


def copy_for_worker(client: Any) -> Any | None:
    """A copy of a client that keeps notes about its last call, for one worker's own use.
    None when the client cannot be copied: it must then be used by one worker only."""
    make = getattr(client, "for_worker", None)
    return make() if callable(make) else None


@contextmanager
def side_by_side(work: Callable[[Item], Result], items: Iterable[Item],
                 workers: int) -> Iterator[Iterator[Result]]:
    """`work(item)` for every item, at most `workers` at a time; gives the results in the
    order of the items.

    One worker is this thread: an item is worked on when its result is asked for, so the
    caller's loop runs as if it called `work` itself.

    With more, an error (or a stop) in one item ends the run when its turn comes in the
    results. No new item starts after it, and the block is left only when the items that
    were being worked on are done. Each runs in a copy of the caller's context, so the
    meter of a web run also counts what the workers spend.
    """
    items = list(items)
    if workers <= 1 or len(items) <= 1:
        yield (work(item) for item in items)
        return
    failed = threading.Event()

    def attempt(item: Item) -> Result | None:
        if failed.is_set():                     # never read: the error comes first in the results
            return None
        try:
            return work(item)
        except BaseException:
            failed.set()
            raise

    pool = ThreadPoolExecutor(min(workers, len(items)), thread_name_prefix="le-worker")
    try:
        tasks = [pool.submit(copy_context().run, attempt, item) for item in items]
        yield (task.result() for task in tasks)
    except KeyboardInterrupt:                   # Ctrl-C reaches this thread only
        meter = active_meter()
        if meter is not None:
            meter.cancel()
        raise
    finally:
        failed.set()
        pool.shutdown(wait=True, cancel_futures=True)
