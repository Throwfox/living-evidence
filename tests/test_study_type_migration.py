"""Tests for Study.study_class / study_design / design_code stored fields,
Study.study_type as a @computed_field, and the legacy-study_type migration
validator (mode="before").
"""
import json
from pathlib import Path

from living_evidence.tools.schema.models import Study, VenueType
from living_evidence.tools.schema.mdio import write_node, read_node


def _study(**kw):
    return Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal, **kw)


def test_new_fields_and_computed_study_type():
    s = _study(study_class="observational", study_design="cohort", design_code="C15208")
    assert s.study_type == "primary"  # observational + non-case_report -> primary tier
    s2 = _study(study_class="observational", study_design="case_report")
    assert s2.study_type == "case_report"
    s3 = _study(study_class="interventional", study_design="rct")
    assert s3.study_type == "rct"
    s4 = _study(study_class="synthesis")
    assert s4.study_type == "synthesis"
    s5 = _study()  # no class -> None
    assert s5.study_type is None


def test_legacy_study_type_migrated_on_load():
    # Legacy JSON had a flat study_type string; validator must translate it.
    raw = {"node_type": "study", "study_id": "s_1",
           "venue_type": "peer-reviewed-journal",
           "study_type": "primary"}
    s = Study.model_validate(raw)
    assert s.study_class == "observational"
    assert s.study_type == "primary"


def test_legacy_case_report_migrated():
    raw = {"node_type": "study", "study_id": "s_1",
           "venue_type": "peer-reviewed-journal",
           "study_type": "case_report"}
    s = Study.model_validate(raw)
    assert s.study_class == "observational"
    assert s.study_design == "case_report"
    assert s.study_type == "case_report"


def test_round_trip_preserves_computed_study_type(tmp_path):
    s = _study(study_class="synthesis", study_design="meta_analysis", design_code="C15329")
    path = tmp_path / "s_1.json"
    write_node(s, path)
    loaded = read_node(path)
    assert isinstance(loaded, Study)
    assert loaded.study_class == "synthesis"
    assert loaded.study_type == "synthesis"
    # study_type must NOT be stored in the JSON (it is computed)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert "study_type" not in data


def test_new_class_wins_over_legacy_key():
    # When explicit study_class is present, legacy key is ignored.
    s = Study.model_validate({"node_type": "study", "study_id": "s_1",
                              "venue_type": "peer-reviewed-journal",
                              "study_type": "primary", "study_class": "preclinical_human"})
    assert s.study_class == "preclinical_human"
