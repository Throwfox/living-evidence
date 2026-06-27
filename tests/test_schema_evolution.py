from living_evidence.tools.schema.models import (
    Study, LifecycleStatus, Verification, StudySystem, VenueType,
)
from living_evidence.tools.schema.mdio import write_md, read_md


def test_study_id_replaces_work_id():
    s = Study(study_id="s_ab12", venue_type=VenueType.preprint)
    assert s.study_id == "s_ab12"
    assert not hasattr(s, "work_id")


def test_classification_nullable_until_p2():
    s = Study(study_id="s_ab12", venue_type=VenueType.preprint)
    assert s.study_type is None
    assert s.study_system is None
    assert s.lifecycle_status == LifecycleStatus.found


def test_verification_field_round_trips(tmp_path):
    s = Study(study_id="s_ab12", venue_type=VenueType.preprint,
              verification=Verification(status="verified", checked_id="pmid:1",
                                        checked_at="2026-06-14"))
    path = tmp_path / "s_ab12.json"
    write_md(s, path)
    loaded = read_md(path)
    assert loaded == s
    assert loaded.verification.status == "verified"


def test_lifecycle_status_advances():
    s = Study(study_id="s_ab12", venue_type=VenueType.preprint,
              lifecycle_status=LifecycleStatus.gated)
    assert s.lifecycle_status == LifecycleStatus.gated
