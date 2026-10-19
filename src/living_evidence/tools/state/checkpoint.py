"""Whole-store snapshot/restore for auto-versioned checkpoints.

Snapshots live under <store>/_checkpoints/<phase>/v<version>/ (leading
underscore matches the existing _queue/_rejected convention for
store-internal, non-content directories) and always exclude _checkpoints/
itself to avoid recursive nesting.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

CHECKPOINTS_DIR = "_checkpoints"
_VERSION_DIR = re.compile(r"v(\d+)")


def checkpoint_dir(store_dir: str | Path, phase: str, version: int) -> Path:
    return Path(store_dir) / CHECKPOINTS_DIR / phase / f"v{version}"


def existing_versions(store_dir: str | Path, phase: str) -> list[int]:
    """Versions that already have a snapshot directory on disk, sorted. Pass to
    `next_checkpoint_version(..., on_disk=...)` so a number is never reused even
    when the ledger's index has lost track of it."""
    phase_dir = Path(store_dir) / CHECKPOINTS_DIR / phase
    if not phase_dir.is_dir():
        return []
    return sorted(int(m.group(1)) for d in phase_dir.iterdir()
                  if d.is_dir() and (m := _VERSION_DIR.fullmatch(d.name)))


def _read_checkpoint_index(state_file: Path):
    """The live ledger's `checkpoints` list, or None if absent/unreadable."""
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data.get("checkpoints") if isinstance(data, dict) else None


def _write_checkpoint_index(state_file: Path, index) -> None:
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(data, dict):
        data["checkpoints"] = index
        state_file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def existing_disk_versions(store_dir: str | Path, phase: str) -> list[int]:
    """Version numbers that already physically exist under _checkpoints/<phase>/,
    regardless of what state.json's checkpoint list currently believes."""
    phase_dir = Path(store_dir) / CHECKPOINTS_DIR / phase
    if not phase_dir.is_dir():
        return []
    out = []
    for child in phase_dir.iterdir():
        if child.is_dir() and child.name.startswith("v"):
            try:
                out.append(int(child.name[1:]))
            except ValueError:
                continue
    return sorted(out)


def next_safe_version(store_dir: str | Path, phase: str, ledger_version: int) -> int:
    """The version to actually use for a new checkpoint: never less than what
    the ledger computed, and never colliding with a directory that already
    exists on disk. These two can diverge after a restore rolls state.json's
    checkpoint history back to a point that predates a later snapshot for
    this phase -- the snapshot directory survives the restore (only
    _checkpoints/ itself is preserved), but the rolled-back ledger no longer
    knows about it, so a naive next-version-per-ledger would collide."""
    disk = existing_disk_versions(store_dir, phase)
    disk_next = disk[-1] + 1 if disk else 1
    return max(ledger_version, disk_next)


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


def reconcile_checkpoint_catalog(store_dir, state) -> None:
    """Recover disk snapshots omitted by legacy restored ledgers, without writing."""
    from living_evidence.tools.state.io import load_state
    from living_evidence.tools.state.ledger import Checkpoint

    catalog = {(c.phase, c.version): c for c in state.checkpoints}
    known_active = dict(state.active_checkpoints)
    for checkpoint in state.checkpoints:
        if checkpoint.phase not in state.active_checkpoints:
            known_active[checkpoint.phase] = max(known_active.get(checkpoint.phase, 0), checkpoint.version)
    for snapshot in (Path(store_dir) / CHECKPOINTS_DIR).glob("*/v*/state.json"):
        phase = snapshot.parent.parent.name
        try:
            version = int(snapshot.parent.name[1:])
            if (phase, version) in catalog:
                continue
            snap = load_state(snapshot.parent)
        except (ValueError, OSError):
            continue
        metadata = next((c for c in snap.checkpoints
                         if c.phase == phase and c.version == version), None)
        catalog[phase, version] = metadata or Checkpoint(
            phase=phase, version=version, timestamp=snap.updated)
        known_active.setdefault(phase, 0)
    state.checkpoints = sorted(catalog.values(), key=lambda c: (c.phase, c.version))
    state.active_checkpoints = known_active


def restore_checkpoint(store_dir: str | Path, phase: str, version: int) -> Path:
    """Make the live store exactly match a prior checkpoint snapshot.

    Clears every top-level entry in store_dir EXCEPT _checkpoints/ itself,
    then copies the snapshot's contents back in. A naive overlay-copy (copy
    snapshot files on top of the live dir without clearing first) would
    leave stale files that exist live but not in the snapshot silently
    corrupting "restore" into "partial merge" - so clear-then-copy is the
    only version that actually satisfies "restore to exactly this point
    in time".

    One exception to "exactly": state.json's `checkpoints` list is carried over
    from the live store. It indexes _checkpoints/, which a restore deliberately
    keeps - rolling the index back would hide every later snapshot (including
    the caller's pre-restore safety net) and let its version number be handed
    out again, so the next run crashes with FileExistsError.
    """
    store = Path(store_dir)
    src = checkpoint_dir(store, phase, version)
    if not src.is_dir():
        raise FileNotFoundError(f"no checkpoint {phase} v{version} at {src}")
    # Keep the catalog outside the scientific state being rolled back.
    from living_evidence.tools.state.io import load_state, save_state
    try:
        prior = load_state(store)
    except (ValueError, FileNotFoundError):
        prior = None
    # Fallback for a ledger the model can't parse: carry the raw index over.
    live_index = _read_checkpoint_index(store / "state.json") if prior is None else None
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
    if live_index is not None:
        _write_checkpoint_index(store / "state.json", live_index)
    if prior is not None:
        restored = load_state(store)
        reconcile_checkpoint_catalog(store, prior)
        catalog = {(c.phase, c.version): c for c in prior.checkpoints}
        # Legacy snapshots predate the explicit active pointer.
        active = {c.phase: 0 for c in catalog.values()}
        active.update(restored.active_checkpoints)
        for checkpoint in restored.checkpoints:
            if checkpoint.phase not in restored.active_checkpoints:
                active[checkpoint.phase] = max(active.get(checkpoint.phase, 0), checkpoint.version)
        active[phase] = version
        restored.active_checkpoints = active
        restored.checkpoints = sorted(catalog.values(), key=lambda c: (c.phase, c.version))
        save_state(restored, store)
    return store
