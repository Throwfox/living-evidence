from living_evidence.tools.schema.models import (
    Study, Claim, CanonicalQuestion, Facet, QuestionKey, StudySystem, VenueType,
)
from living_evidence.tools.schema.mdio import write_md
from living_evidence.tools.schema.validator import validate_file


def _write_study(dirpath, study_id="s_ab12"):
    s = Study(study_id=study_id, study_class="observational",
              study_system=StudySystem.human, venue_type=VenueType.peer_reviewed_journal)
    path = dirpath / f"{study_id}.json"
    write_md(s, path)
    return path


def test_valid_study_in_studies_dir(tmp_path):
    studies = tmp_path / "studies"
    studies.mkdir()
    path = _write_study(studies)
    errors = validate_file(path)
    assert errors == []


def test_id_prefix_mismatch_flagged(tmp_path):
    studies = tmp_path / "studies"
    studies.mkdir()
    path = _write_study(studies, study_id="x_bad01")
    errors = validate_file(path)
    assert any("id prefix" in e for e in errors)


def test_wrong_folder_flagged(tmp_path):
    claims = tmp_path / "claims"
    claims.mkdir()
    path = _write_study(claims)  # a study file placed under claims/
    errors = validate_file(path)
    assert any("folder" in e for e in errors)


def test_malformed_model_flagged(tmp_path):
    studies = tmp_path / "studies"
    studies.mkdir()
    path = studies / "w_bad.json"
    # valid JSON but missing required fields (venue_type) -> schema invalid
    path.write_text('{"node_type": "study", "study_id": "s_bad"}')
    errors = validate_file(path)
    assert any("schema" in e for e in errors)


def test_non_json_file_flagged(tmp_path):
    studies = tmp_path / "studies"
    studies.mkdir()
    path = studies / "s_bad.json"
    path.write_text("not json at all{")
    errors = validate_file(path)
    assert any("invalid JSON" in e for e in errors)
