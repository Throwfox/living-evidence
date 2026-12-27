"""What was read from a file, kept in memory while the file stays as it was.

A project is thousands of small JSON files, and most questions about it (where does
each step stand, what is left to do) read all of them. Looking at a file's times,
size and number on disk is some fifty times cheaper than reading it, so what was
read is reused as long as all of those are the same, and read again otherwise.
Nothing is written to the project, and nothing outlives the program.

What `remembered` returns is shared between callers: treat it as read-only.
"""
from __future__ import annotations

import hashlib
import os
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, NamedTuple, TypeVar

T = TypeVar("T")
LIMIT = 60_000                        # files; the oldest go first
# A file changed this recently may change again without its times showing it, so
# nothing about it is kept yet.
SETTLED_NS = 50_000_000
# Written while a step runs (the page asks for it separately), or never read by a page.
_NOT_THE_PROJECT = {".progress.json", ".DS_Store", "_checkpoints"}

_kept: OrderedDict[tuple[str, str], tuple[tuple, Any]] = OrderedDict()
_lock = threading.Lock()


def _signature(found: os.stat_result) -> tuple[int, int, int, int]:
    return found.st_mtime_ns, found.st_ctime_ns, found.st_size, found.st_ino


def _settled(changed_ns: int) -> bool:
    return time.time_ns() - changed_ns >= SETTLED_NS


def _keep(key: tuple[str, str], signature: tuple, value: Any) -> None:
    with _lock:
        _kept[key] = (signature, value)
        _kept.move_to_end(key)
        while len(_kept) > LIMIT:
            _kept.popitem(last=False)


def remembered(path: str | Path, read: Callable[[Path], T], kind: str) -> T:
    """`read(path)`, or what it returned last time if the file has not changed since.
    `kind` names what `read` makes of the file. Errors are raised, never kept."""
    key, signature = (kind, str(path)), _signature(os.stat(path))
    with _lock:
        kept = _kept.get(key)
        if kept is not None and kept[0] == signature:
            _kept.move_to_end(key)
            return kept[1]
    value = read(Path(path))
    if _settled(max(signature[:2])):
        _keep(key, signature, value)
    return value


def shared_node(path: str | Path):
    """`read_node`, remembered. For reading only: change a `model_copy`, not this."""
    from living_evidence.tools.schema.mdio import read_node
    return remembered(path, read_node, "node")


def content_digest(path: str | Path) -> bytes:
    return remembered(path, lambda p: hashlib.sha256(p.read_bytes()).digest(), "digest")


def made_from(raw: bytes, make: Callable[[bytes], T], kind: str) -> T:
    """`make(raw)`, kept by the content itself: the same bytes always give the same text."""
    key = (kind, hashlib.sha256(raw).hexdigest())
    with _lock:
        kept = _kept.get(key)
        if kept is not None:
            _kept.move_to_end(key)
            return kept[1]
    value = make(raw)
    _keep(key, (), value)
    return value


class ProjectSignature(NamedTuple):
    key: str
    settled: bool                     # False while something changed a moment ago


def project_signature(store_dir: str | Path, *, audit: bool = False) -> ProjectSignature:
    """One value for every file in a project as it is on disk now; any file added, taken
    away or changed gives another. Backups and the run's progress are left out, and so
    are the run records in `_audit` unless `audit`."""
    total, newest = hashlib.sha256(), 0
    skip = _NOT_THE_PROJECT if audit else _NOT_THE_PROJECT | {"_audit"}

    def walk(directory: str, top: bool) -> None:
        nonlocal newest
        try:
            entries = sorted(os.scandir(directory), key=lambda e: e.name)
        except OSError:
            return
        for entry in entries:
            if entry.name == ".DS_Store" or (top and entry.name in skip):
                continue
            try:
                found = entry.stat()
            except OSError:           # taken away while looking
                total.update(f"{entry.path} gone\n".encode())
                continue
            if entry.is_dir():
                total.update(f"{entry.path}/\n".encode())
                walk(entry.path, False)
            else:
                newest = max(newest, found.st_mtime_ns, found.st_ctime_ns)
                total.update(f"{entry.path} {_signature(found)}\n".encode())
    walk(str(store_dir), True)
    return ProjectSignature(total.hexdigest(), _settled(newest))
