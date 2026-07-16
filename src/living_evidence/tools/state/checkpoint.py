"""Whole-store snapshot/restore for auto-versioned checkpoints.

Snapshots live under <store>/_checkpoints/<phase>/v<version>/ (leading
underscore matches the existing _queue/_rejected convention for
store-internal, non-content directories) and always exclude _checkpoints/
itself to avoid recursive nesting.
"""
from __future__ import annotations

import shutil
from pathlib import Path

CHECKPOINTS_DIR = "_checkpoints"


def checkpoint_dir(store_dir: str | Path, phase: str, version: int) -> Path:
    return Path(store_dir) / CHECKPOINTS_DIR / phase / f"v{version}"


def snapshot_store(store_dir: str | Path, phase: str, version: int) -> Path:
    """Copy the whole store into _checkpoints/<phase>/v<version>/, excluding
    _checkpoints/ itself. Versions are immutable once written."""
    store = Path(store_dir)
    dest = checkpoint_dir(store, phase, version)
    if dest.exists():
        raise FileExistsError(f"checkpoint {phase} v{version} already exists at {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(store, dest, ignore=shutil.ignore_patterns(CHECKPOINTS_DIR))
    return dest


def restore_checkpoint(store_dir: str | Path, phase: str, version: int) -> Path:
    """Make the live store exactly match a prior checkpoint snapshot.

    Clears every top-level entry in store_dir EXCEPT _checkpoints/ itself,
    then copies the snapshot's contents back in. A naive overlay-copy (copy
    snapshot files on top of the live dir without clearing first) would
    leave stale files that exist live but not in the snapshot silently
    corrupting "restore" into "partial merge" - so clear-then-copy is the
    only version that actually satisfies "restore to exactly this point
    in time".
    """
    store = Path(store_dir)
    src = checkpoint_dir(store, phase, version)
    if not src.is_dir():
        raise FileNotFoundError(f"no checkpoint {phase} v{version} at {src}")
    for entry in store.iterdir():
        if entry.name == CHECKPOINTS_DIR:
            continue
        if entry.is_dir():
            shutil.rmtree(entry)
        else:
            entry.unlink()
    for entry in src.iterdir():
        dest = store / entry.name
        if entry.is_dir():
            shutil.copytree(entry, dest)
        else:
            shutil.copy2(entry, dest)
    return store
