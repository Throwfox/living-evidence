"""Whole-store snapshot/restore for auto-versioned checkpoints.

Snapshots live under <store>/_checkpoints/<phase>/v<version>/ (leading
underscore matches the existing _queue/_rejected convention for
store-internal, non-content directories) and always exclude _checkpoints/
itself to avoid recursive nesting.
"""
from __future__ import annotations

import shutil
import uuid
from pathlib import Path

CHECKPOINTS_DIR = "_checkpoints"
# The progress of the run in hand: about the run, so not part of the project.
_HEARTBEAT = (".progress.json", ".progress.json.tmp")


def checkpoint_dir(store_dir: str | Path, phase: str, version: int) -> Path:
    return Path(store_dir) / CHECKPOINTS_DIR / phase / f"v{version}"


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


def snapshot_store(store_dir: str | Path, phase: str, version: int, *,
                   into: str | Path | None = None) -> Path:
    """Copy the whole store into _checkpoints/<phase>/v<version>/, excluding
    _checkpoints/ itself. Versions are immutable once written. The copy gets its
    name only when it is complete, so one cut short is never taken for a version.
    `into` puts it under another folder's catalog instead of the store's own."""
    store = Path(store_dir)
    dest = checkpoint_dir(into or store, phase, version)
    if dest.exists():
        raise FileExistsError(f"checkpoint {phase} v{version} already exists at {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_name(f".{dest.name}.partial-{uuid.uuid4().hex}")
    try:
        shutil.copytree(store, partial, ignore=shutil.ignore_patterns(CHECKPOINTS_DIR, *_HEARTBEAT))
        partial.rename(dest)
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise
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

    Everything in store_dir except _checkpoints/ is replaced: an overlay copy
    would leave files that are live but not in the snapshot, a partial merge.
    The replacement is copied in full first and then swapped in by renaming, so a
    full disk or a crash while copying leaves the live store as it was, and a
    failed swap is put back.
    """
    from living_evidence.tools.state.io import load_state, save_state
    store = Path(store_dir)
    src = checkpoint_dir(store, phase, version)
    if not src.is_dir():
        raise FileNotFoundError(f"no checkpoint {phase} v{version} at {src}")
    try:
        prior = load_state(store)
    except (ValueError, FileNotFoundError):
        prior = None
    token = uuid.uuid4().hex
    staged = store / CHECKPOINTS_DIR / f".restoring-{token}"
    replaced = store / CHECKPOINTS_DIR / f".replaced-{token}"
    try:
        shutil.copytree(src, staged, ignore=shutil.ignore_patterns(*_HEARTBEAT))
        if prior is not None:
            restored = load_state(staged)
            _keep_catalog_and_spend(store, prior, restored, phase, version)
            save_state(restored, staged)
        _swap(store, staged, replaced)
    except BaseException:
        shutil.rmtree(staged, ignore_errors=True)
        raise
    shutil.rmtree(staged, ignore_errors=True)
    shutil.rmtree(replaced, ignore_errors=True)
    return store


def _swap(store: Path, staged: Path, replaced: Path) -> None:
    """Exchange the live entries for the staged ones; on any failure, undo it."""
    moves: list[tuple[Path, Path]] = []

    def move(entry: Path, target: Path) -> None:
        entry.rename(target)
        moves.append((entry, target))
    replaced.mkdir()
    try:
        for entry in list(store.iterdir()):
            if entry.name != CHECKPOINTS_DIR and entry.name not in _HEARTBEAT:
                move(entry, replaced / entry.name)
        for entry in list(staged.iterdir()):
            move(entry, store / entry.name)
    except BaseException:
        for was, now in reversed(moves):
            now.rename(was)
        replaced.rmdir()
        raise


def _keep_catalog_and_spend(store: Path, prior, restored, phase: str, version: int) -> None:
    """Carry over what a restore must not roll back: the list of snapshots, and money spent."""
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
    # Restoring an older snapshot must not rewind the recorded spend or drop the
    # budget set since it was taken.
    restored.budget_usd = prior.budget_usd
    restored.spend_usd = dict(prior.spend_usd)
