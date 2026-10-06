from living_evidence.tools.state.ledger import (
    new_state, next_checkpoint_version, record_checkpoint,
)

NOW = "2026-07-15T00:00:00+00:00"


def test_next_checkpoint_version_starts_at_1():
    s = new_state("store", now=NOW)
    assert next_checkpoint_version(s, "extract") == 1


def test_next_checkpoint_version_increments_per_phase_independently():
    s = new_state("store", now=NOW)
    record_checkpoint(s, "extract", config={}, counts={}, now=NOW)
    assert next_checkpoint_version(s, "extract") == 2
    assert next_checkpoint_version(s, "mismatch") == 1


def test_record_checkpoint_appends_and_returns():
    s = new_state("store", now=NOW)
    cp = record_checkpoint(s, "extract", config={"model": "haiku"}, counts={"claims": 5}, now=NOW)
    assert cp.phase == "extract"
    assert cp.version == 1
    assert s.checkpoints[-1] is cp
    assert s.checkpoints[-1].config == {"model": "haiku"}
    assert s.checkpoints[-1].counts == {"claims": 5}


def test_record_checkpoint_second_call_same_phase_is_v2():
    s = new_state("store", now=NOW)
    record_checkpoint(s, "extract", config={"model": "haiku"}, counts={}, now=NOW)
    cp2 = record_checkpoint(s, "extract", config={"model": "opus"}, counts={}, now=NOW)
    assert cp2.version == 2
    assert len(s.checkpoints) == 2


def test_record_checkpoint_appends_lineage_event():
    s = new_state("store", now=NOW)
    record_checkpoint(s, "extract", config={}, counts={}, now=NOW)
    assert any(e.kind == "checkpoint" for e in s.lineage)


def test_next_checkpoint_version_skips_versions_already_on_disk():
    # Ledger knows v1, but v2/v3 directories exist (index lost) - never reuse them.
    s = new_state("store", now=NOW)
    record_checkpoint(s, "find", config={}, counts={}, now=NOW)
    assert next_checkpoint_version(s, "find", on_disk=[1, 2, 3]) == 4


def test_record_checkpoint_respects_on_disk_versions():
    s = new_state("store", now=NOW)
    cp = record_checkpoint(s, "find", config={}, counts={}, now=NOW, on_disk=[1, 2])
    assert cp.version == 3
