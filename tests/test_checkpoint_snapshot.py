import json

import pytest

from living_evidence.tools.state.checkpoint import (
    CHECKPOINTS_DIR, checkpoint_dir, existing_versions, snapshot_store, restore_checkpoint,
)


def _seed(store):
    store.mkdir(parents=True, exist_ok=True)
    (store / "claims").mkdir()
    (store / "claims" / "c_1.json").write_text('{"claim_id": "c_1"}', encoding="utf-8")
    (store / "state.json").write_text('{"query": "v1"}', encoding="utf-8")


def test_snapshot_store_copies_files(tmp_path):
    store = tmp_path / "store"
    _seed(store)
    dest = snapshot_store(store, "extract", 1)
    assert dest == checkpoint_dir(store, "extract", 1)
    assert (dest / "claims" / "c_1.json").exists()
    assert (dest / "state.json").read_text(encoding="utf-8") == '{"query": "v1"}'


def test_snapshot_store_excludes_checkpoints_dir_no_recursive_nesting(tmp_path):
    store = tmp_path / "store"
    _seed(store)
    snapshot_store(store, "extract", 1)          # creates _checkpoints/extract/v1/
    dest2 = snapshot_store(store, "extract", 2)  # must not copy _checkpoints/ into itself
    assert not (dest2 / CHECKPOINTS_DIR).exists()


def test_snapshot_store_raises_if_version_exists(tmp_path):
    store = tmp_path / "store"
    _seed(store)
    snapshot_store(store, "extract", 1)
    with pytest.raises(FileExistsError):
        snapshot_store(store, "extract", 1)


def test_snapshot_versions_are_independent(tmp_path):
    store = tmp_path / "store"
    _seed(store)
    snapshot_store(store, "extract", 1)
    (store / "claims" / "c_1.json").write_text('{"claim_id": "c_1", "edited": true}',
                                                encoding="utf-8")
    snapshot_store(store, "extract", 2)
    v1 = checkpoint_dir(store, "extract", 1) / "claims" / "c_1.json"
    v2 = checkpoint_dir(store, "extract", 2) / "claims" / "c_1.json"
    assert "edited" not in v1.read_text(encoding="utf-8")
    assert "edited" in v2.read_text(encoding="utf-8")


def test_restore_checkpoint_removes_files_added_after_snapshot(tmp_path):
    store = tmp_path / "store"
    _seed(store)
    snapshot_store(store, "extract", 1)
    (store / "claims" / "c_2.json").write_text('{"claim_id": "c_2"}', encoding="utf-8")
    assert (store / "claims" / "c_2.json").exists()

    restore_checkpoint(store, "extract", 1)

    assert not (store / "claims" / "c_2.json").exists()
    assert (store / "claims" / "c_1.json").exists()


def test_restore_checkpoint_raises_if_version_missing(tmp_path):
    store = tmp_path / "store"
    _seed(store)
    with pytest.raises(FileNotFoundError):
        restore_checkpoint(store, "extract", 1)


def test_restore_preserves_checkpoints_dir_itself(tmp_path):
    store = tmp_path / "store"
    _seed(store)
    snapshot_store(store, "extract", 1)
    snapshot_store(store, "extract", 2)
    restore_checkpoint(store, "extract", 1)
    assert checkpoint_dir(store, "extract", 1).exists()
    assert checkpoint_dir(store, "extract", 2).exists()


def test_restore_keeps_live_checkpoint_index(tmp_path):
    """_checkpoints/ survives a restore, so its index in state.json must too -
    otherwise later snapshots vanish from the ledger and their version numbers
    get handed out again (FileExistsError on the next run)."""
    store = tmp_path / "store"
    store.mkdir()
    (store / "state.json").write_text(json.dumps({"query": "old", "checkpoints": []}), encoding="utf-8")
    snapshot_store(store, "find", 1)
    live = [{"phase": "find", "version": 1}, {"phase": "find", "version": 2}]
    (store / "state.json").write_text(json.dumps({"query": "new", "checkpoints": live}), encoding="utf-8")

    restore_checkpoint(store, "find", 1)

    restored = json.loads((store / "state.json").read_text(encoding="utf-8"))
    assert restored["query"] == "old"          # content rolled back
    assert restored["checkpoints"] == live     # index of what's on disk kept


def test_existing_versions_lists_snapshot_dirs(tmp_path):
    store = tmp_path / "store"
    _seed(store)
    snapshot_store(store, "find", 1)
    snapshot_store(store, "find", 3)
    (store / CHECKPOINTS_DIR / "find" / "notes").mkdir()   # not a vN dir - ignored
    assert existing_versions(store, "find") == [1, 3]
    assert existing_versions(store, "extract") == []
