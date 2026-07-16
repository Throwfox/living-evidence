import pytest

from living_evidence.tools.state.checkpoint import (
    CHECKPOINTS_DIR, checkpoint_dir, snapshot_store, restore_checkpoint,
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
