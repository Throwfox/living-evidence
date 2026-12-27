"""Answers the pages need about a project, kept while no file of the project changes.

Every use looks at the project's files first (their times, sizes and numbers on disk),
so an answer is never older than the files: a change made by a step, by hand or by
another program is seen by the next page. An answer is kept in memory only.
"""
from __future__ import annotations

import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, Hashable, TypeVar

from living_evidence.tools.file_memory import project_signature

T = TypeVar("T")
LIMIT = 200
_kept: OrderedDict[tuple, tuple[str, Any]] = OrderedDict()
_working: dict[tuple, threading.Lock] = {}
_lock = threading.Lock()


def answer(store: str | Path, name: str, work: Callable[[], T], *,
           depends_on: Hashable = (), audit: bool = False) -> T:
    """`work()`, or what it answered last time if nothing in the project changed since.

    `depends_on` holds everything outside the project the answer rests on (settings,
    another file's signature). `audit` counts the run records as part of the project.
    Requests for the same answer at the same time wait for one piece of work. What is
    returned is shared: read it, do not change it."""
    store = Path(store).resolve()
    key = (str(store), name, depends_on)
    with _lock:
        working = _working.setdefault(key, threading.Lock())
    with working:
        now = project_signature(store, audit=audit)        # before the work, so a change made
        kept = _kept.get(key)                              # meanwhile is seen next time
        if kept is not None and kept[0] == now.key:
            return kept[1]
        value = work()
        with _lock:
            _kept.pop(key, None)
            if now.settled:
                _kept[key] = (now.key, value)
            while len(_kept) > LIMIT:
                _working.pop(_kept.popitem(last=False)[0], None)
        return value


def file_signature(path: str | Path) -> tuple:
    """A file outside the project, for `depends_on`."""
    try:
        found = Path(path).stat()
    except OSError:
        return ()
    return found.st_mtime_ns, found.st_ctime_ns, found.st_size, found.st_ino
