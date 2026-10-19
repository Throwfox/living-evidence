"""Regression test for a bug found by manual verification: restoring a phase
rolls state.json's checkpoint list back to an earlier point (by design -- see
state/checkpoint.py's known-limitation docs). If a NEW checkpoint for that
same phase is then created (either the restore's own safety-net snapshot, or
a later normal stage run), computing its version from the (now stale) ledger
alone can collide with a directory that already exists on disk from before
the restore -- crashing with FileExistsError. next_safe_version + the
version= override on record_checkpoint fix this."""
from living_evidence.tools.state.checkpoint import (
    next_safe_version, snapshot_store, restore_checkpoint, existing_disk_versions,
)
from living_evidence.tools.state.ledger import (
    new_state, next_checkpoint_version, record_checkpoint,
)
from living_evidence.tools.state.io import save_state, load_state

NOW = "2026-07-23T00:00:00+00:00"


def _seed(store):
    store.mkdir(parents=True, exist_ok=True)
    (store / "marker.txt").write_text("v1", encoding="utf-8")
    save_state(new_state(str(store), now=NOW), store)


def test_next_safe_version_is_disk_aware_after_stale_restore(tmp_path):
    store = tmp_path / "store"
    _seed(store)

    # Two real checkpoints exist on disk for "mismatch".
    state = load_state(store)
    v1 = next_safe_version(store, "mismatch", next_checkpoint_version(state, "mismatch"))
    record_checkpoint(state, "mismatch", config={}, counts={}, now=NOW, version=v1)
    snapshot_store(store, "mismatch", v1)
    save_state(state, store)

    state = load_state(store)
    v2 = next_safe_version(store, "mismatch", next_checkpoint_version(state, "mismatch"))
    record_checkpoint(state, "mismatch", config={}, counts={}, now=NOW, version=v2)
    snapshot_store(store, "mismatch", v2)
    save_state(state, store)

    assert existing_disk_versions(store, "mismatch") == [1, 2]

    # Restore scientific state while retaining the full checkpoint catalog.
    restore_checkpoint(store, "mismatch", v1)
    rolled_back_state = load_state(store)
    ledger_next = next_checkpoint_version(rolled_back_state, "mismatch")
    # restore_checkpoint now keeps the live checkpoint index (it is not rolled
    # back with the snapshot), so the ledger still knows about v1 and v2. The
    # disk-aware next_safe_version below remains as a second line of defence.
    assert ledger_next == 3

    # Disk-aware numbering still protects legacy or incomplete catalogs.
    safe = next_safe_version(store, "mismatch", ledger_next)
    assert safe == 3
    snapshot_store(store, "mismatch", safe)   # must not raise FileExistsError
    assert existing_disk_versions(store, "mismatch") == [1, 2, 3]


def test_existing_disk_versions_empty_when_never_checkpointed(tmp_path):
    store = tmp_path / "store"
    _seed(store)
    assert existing_disk_versions(store, "mismatch") == []


def test_next_safe_version_matches_ledger_when_no_disk_versions_exist(tmp_path):
    store = tmp_path / "store"
    _seed(store)
    assert next_safe_version(store, "mismatch", 1) == 1
