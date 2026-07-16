import pytest

from living_evidence.tools.pipeline.queue_review import accept_queued_study, reject_queued_study
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import LifecycleStatus, Study, Verification, VenueType

NOW = "2026-07-16T00:00:00+00:00"


def _seed_queued(store, study_id="s_1"):
    (store / "_queue").mkdir(parents=True, exist_ok=True)
    (store / "studies").mkdir(parents=True, exist_ok=True)
    (store / "_rejected").mkdir(parents=True, exist_ok=True)
    study = Study(study_id=study_id, venue_type=VenueType.peer_reviewed_journal,
                 title="Q1", body="abstract text",
                 verification=Verification(status="unverified", note="citation not found"))
    write_node(study, store / "_queue" / f"{study_id}.json")
    return study


def test_accept_queued_study_moves_to_studies_and_removes_from_queue(tmp_path):
    _seed_queued(tmp_path)
    accept_queued_study(tmp_path, "s_1", now=NOW)

    assert not (tmp_path / "_queue" / "s_1.json").exists()
    promoted = read_node(tmp_path / "studies" / "s_1.json")
    assert promoted.lifecycle_status == LifecycleStatus.gated
    assert "manually accepted" in promoted.verification.note
    assert promoted.body == "abstract text"  # unrelated fields preserved


def test_reject_queued_study_moves_to_rejected_and_removes_from_queue(tmp_path):
    _seed_queued(tmp_path)
    reject_queued_study(tmp_path, "s_1", now=NOW, note="looks fabricated")

    assert not (tmp_path / "_queue" / "s_1.json").exists()
    rejected = read_node(tmp_path / "_rejected" / "s_1.json")
    assert "manually rejected" in rejected.verification.note
    assert "looks fabricated" in rejected.verification.note


def test_accept_missing_queued_study_raises(tmp_path):
    (tmp_path / "_queue").mkdir(parents=True)
    with pytest.raises(FileNotFoundError):
        accept_queued_study(tmp_path, "nope", now=NOW)
