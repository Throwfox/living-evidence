import json

import pytest

import living_evidence.tools.state.importer as importer_module
from living_evidence.tools.normalize.resilience import claims_fingerprint
from living_evidence.tools.state.checkpoint import checkpoint_dir, snapshot_store
from living_evidence.tools.state.importer import (
    CheckpointImportError,
    import_checkpoint,
    inspect_checkpoint,
)
from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import (
    PhaseState,
    PhaseStatus,
    Picos,
    Protocol,
    SCHEMA_VERSION,
    new_state,
    record_checkpoint,
)

NOW = "2026-10-18T12:00:00+00:00"


def _protocol():
    return Protocol(
        research_question="Do GLP-1 receptor agonists affect cancer outcomes?",
        picos=Picos(
            population="adults",
            intervention="GLP-1 receptor agonists",
            comparator="control",
            outcome="cancer",
            study_design="comparative studies",
        ),
        inclusion=["Reports a protocol-specific outcome"],
        exclusion=["No relevant outcome"],
        scope_string="GLP-1 receptor agonists and cancer outcomes",
    )


def _seed_checkpoint(tmp_path, *, phase="extract", version=3,
                     schema_version=SCHEMA_VERSION, status=PhaseStatus.done):
    store = tmp_path / "source"
    store.mkdir()
    (store / "studies").mkdir()
    (store / "claims").mkdir()
    (store / "studies" / "s_1.json").write_text(json.dumps({
        "study_id": "s_1",
        "extracted_schema_version": schema_version,
    }), encoding="utf-8")
    (store / "claims" / "c_1.json").write_text(json.dumps({
        "claim_id": "c_1",
        "study_id": "s_1",
    }), encoding="utf-8")

    state = new_state(str(store), now=NOW, project_name="Historical GLP-1 project")
    state.protocol = _protocol()
    state.phases["find"] = PhaseState(
        status=PhaseStatus.done, counts={"studies": 1}, last_run=NOW)
    state.phases["gate"] = PhaseState(
        status=PhaseStatus.done, counts={"accepted": 1}, last_run=NOW)
    state.phases["extract"] = PhaseState(
        status=status, counts={"studies_extracted": 1, "claims": 1}, last_run=NOW)
    if phase == "normalize":
        state.phases["normalize"] = PhaseState(
            status=status, counts={"claims_coded": 1}, last_run=NOW)
        (store / "normalization-completion.json").write_text(json.dumps({
            "completion_gate": {"passed": status == PhaseStatus.done},
            "claims_fingerprint": claims_fingerprint(store),
        }), encoding="utf-8")
    save_state(state, store)

    # Match the production checkpoint order: the immutable snapshot is taken
    # before the live state is saved with its new catalog entry.
    record_checkpoint(state, phase, config={"model": "test"},
                      counts={"claims": 1}, now=NOW, version=version)
    snapshot_store(store, phase, version)
    save_state(state, store)
    return store


def _issue_codes(inspection):
    return {issue.code for issue in inspection.issues}


def test_inspect_valid_checkpoint_reports_manifest_and_next_stage(tmp_path):
    source = _seed_checkpoint(tmp_path)
    target = tmp_path / "imported"

    inspection = inspect_checkpoint(source, "extract", 3, target)

    assert inspection.compatible is True
    assert inspection.selected_phase_complete is True
    assert inspection.downstream_ready is True
    assert inspection.next_stage == "normalize"
    assert inspection.protocol_sha256
    assert inspection.extraction_schema_versions == [SCHEMA_VERSION]
    assert inspection.checkpoint_counts == {"claims": 1}
    assert inspection.file_count == len(inspection.manifest) >= 3
    assert inspection.total_bytes > 0
    assert inspection.content_sha256
    assert "checkpoint_metadata_missing" not in _issue_codes(inspection)
    assert not target.exists()


def test_dry_run_does_not_create_target(tmp_path):
    source = _seed_checkpoint(tmp_path)
    target = tmp_path / "dry-run-target"

    report = import_checkpoint(source, "extract", 3, target, dry_run=True)

    assert report.dry_run is True
    assert report.imported is False
    assert report.inspection.compatible is True
    assert not target.exists()


def test_import_creates_self_contained_store_and_rebases_catalog(tmp_path):
    source = _seed_checkpoint(tmp_path)
    target = tmp_path / "imported"

    report = import_checkpoint(
        source, "extract", 3, target,
        project_name="Imported validation store", now=NOW,
    )

    assert report.imported is True
    assert report.target_checkpoint_phase == "extract"
    assert report.target_checkpoint_version == 1
    assert (target / "claims" / "c_1.json").is_file()
    assert (target / "studies" / "s_1.json").is_file()
    assert (target / report.audit_report).is_file()
    assert (checkpoint_dir(target, "extract", 1) / "state.json").is_file()
    assert (checkpoint_dir(target, "extract", 1) / report.audit_report).is_file()

    state = load_state(target)
    assert state.store_path == str(target.resolve())
    assert state.project_name == "Imported validation store"
    assert [(item.phase, item.version) for item in state.checkpoints] == [("extract", 1)]
    assert state.active_checkpoints == {"extract": 1}
    assert any(item.kind == "checkpoint-import" for item in state.lineage)
    assert any(item.kind == "checkpoint" for item in state.lineage)

    audit = json.loads((target / report.audit_report).read_text(encoding="utf-8"))
    assert audit["import_id"] == report.import_id
    assert audit["inspection"]["source_version"] == 3
    assert audit["inspection"]["content_sha256"] == report.inspection.content_sha256

    source_state = load_state(source)
    assert source_state.store_path == str(source)
    assert source_state.active_checkpoints == {"extract": 3}


def test_import_preserves_partial_state_and_reports_resume_stage(tmp_path):
    source = _seed_checkpoint(tmp_path, status=PhaseStatus.blocked)
    target = tmp_path / "partial-import"

    inspection = inspect_checkpoint(source, "extract", 3, target)
    assert inspection.compatible is True
    assert inspection.selected_phase_complete is False
    assert inspection.downstream_ready is False
    assert inspection.next_stage == "extract"
    assert "selected_phase_incomplete" in _issue_codes(inspection)

    report = import_checkpoint(source, "extract", 3, target, now=NOW)
    assert report.imported is True
    assert load_state(target).phases["extract"].status == PhaseStatus.blocked


def test_older_extraction_schema_resumes_at_extract(tmp_path):
    source = _seed_checkpoint(tmp_path, schema_version=SCHEMA_VERSION - 1)
    inspection = inspect_checkpoint(source, "extract", 3, tmp_path / "imported")

    assert inspection.compatible is True
    assert inspection.requires_reextract is True
    assert inspection.downstream_ready is False
    assert inspection.next_stage == "extract"
    assert "extraction_schema_outdated" in _issue_codes(inspection)


def test_missing_extraction_schema_resumes_at_extract(tmp_path):
    source = _seed_checkpoint(tmp_path)
    study_path = checkpoint_dir(source, "extract", 3) / "studies" / "s_1.json"
    study = json.loads(study_path.read_text(encoding="utf-8"))
    study.pop("extracted_schema_version")
    study_path.write_text(json.dumps(study), encoding="utf-8")

    inspection = inspect_checkpoint(source, "extract", 3, tmp_path / "imported")

    assert inspection.compatible is True
    assert inspection.requires_reextract is True
    assert inspection.next_stage == "extract"
    assert "extraction_schema_missing" in _issue_codes(inspection)


def test_unextracted_study_without_schema_does_not_force_extract_resume(tmp_path):
    source = _seed_checkpoint(
        tmp_path, phase="normalize", version=8, status=PhaseStatus.blocked)
    live_state = load_state(source)
    live_state.phases["extract"].counts.update({
        "studies_extracted": 1,
        "needs_fulltext": 1,
    })
    save_state(live_state, source)

    snapshot = checkpoint_dir(source, "normalize", 8)
    unextracted = {
        "study_id": "s_unavailable",
        "lifecycle_status": "gated",
        "claims": [],
    }
    (snapshot / "studies" / "s_unavailable.json").write_text(
        json.dumps(unextracted), encoding="utf-8")

    inspection = inspect_checkpoint(source, "normalize", 8, tmp_path / "imported")

    assert inspection.compatible is True
    assert inspection.requires_reextract is False
    assert inspection.next_stage == "normalize"
    assert "extraction_schema_missing" not in _issue_codes(inspection)


def test_newer_extraction_schema_blocks_import(tmp_path):
    source = _seed_checkpoint(tmp_path, schema_version=SCHEMA_VERSION + 1)
    target = tmp_path / "imported"
    inspection = inspect_checkpoint(source, "extract", 3, target)

    assert inspection.compatible is False
    assert "extraction_schema_too_new" in _issue_codes(inspection)
    with pytest.raises(CheckpointImportError) as caught:
        import_checkpoint(source, "extract", 3, target)
    assert caught.value.inspection.compatible is False
    assert not target.exists()


def test_missing_state_blocks_import(tmp_path):
    source = _seed_checkpoint(tmp_path)
    snapshot = checkpoint_dir(source, "extract", 3)
    (snapshot / "state.json").unlink()
    target = tmp_path / "imported"

    inspection = inspect_checkpoint(source, "extract", 3, target)
    assert inspection.compatible is False
    assert "state_missing" in _issue_codes(inspection)
    with pytest.raises(CheckpointImportError):
        import_checkpoint(source, "extract", 3, target)
    assert not target.exists()


def test_existing_target_is_never_overwritten(tmp_path):
    source = _seed_checkpoint(tmp_path)
    target = tmp_path / "existing-target"
    target.mkdir()
    marker = target / "keep.txt"
    marker.write_text("preserve", encoding="utf-8")

    inspection = inspect_checkpoint(source, "extract", 3, target)
    assert inspection.compatible is False
    assert "target_store_exists" in _issue_codes(inspection)
    with pytest.raises(CheckpointImportError):
        import_checkpoint(source, "extract", 3, target)
    assert marker.read_text(encoding="utf-8") == "preserve"


def test_failure_during_import_leaves_no_target_or_temporary_store(tmp_path, monkeypatch):
    source = _seed_checkpoint(tmp_path)
    target = tmp_path / "imported"

    def fail_snapshot(*_args, **_kwargs):
        raise RuntimeError("simulated snapshot failure")

    monkeypatch.setattr(importer_module, "snapshot_store", fail_snapshot)
    with pytest.raises(RuntimeError, match="simulated snapshot failure"):
        import_checkpoint(source, "extract", 3, target, now=NOW)

    assert not target.exists()
    assert not list(tmp_path.glob(".imported.importing-*"))


def test_normalization_gate_failure_resumes_at_normalize(tmp_path):
    source = _seed_checkpoint(tmp_path, phase="normalize")
    snapshot = checkpoint_dir(source, "normalize", 3)
    completion = json.loads((snapshot / "normalization-completion.json").read_text(
        encoding="utf-8"))
    completion["completion_gate"]["passed"] = False
    (snapshot / "normalization-completion.json").write_text(
        json.dumps(completion), encoding="utf-8")

    inspection = inspect_checkpoint(source, "normalize", 3, tmp_path / "imported")
    assert inspection.compatible is True
    assert inspection.selected_phase_complete is True
    assert inspection.downstream_ready is False
    assert inspection.next_stage == "normalize"
    assert "normalization_gate_incomplete" in _issue_codes(inspection)


def test_normalization_claim_fingerprint_mismatch_resumes_at_normalize(tmp_path):
    source = _seed_checkpoint(tmp_path, phase="normalize")
    snapshot = checkpoint_dir(source, "normalize", 3)
    claim_path = snapshot / "claims" / "c_1.json"
    claim = json.loads(claim_path.read_text(encoding="utf-8"))
    claim["population"] = {"label": "changed after normalization"}
    claim_path.write_text(json.dumps(claim), encoding="utf-8")

    inspection = inspect_checkpoint(source, "normalize", 3, tmp_path / "imported")

    assert inspection.compatible is True
    assert inspection.downstream_ready is False
    assert inspection.next_stage == "normalize"
    issue = next(item for item in inspection.issues
                 if item.code == "normalization_gate_incomplete")
    assert "claims changed after Normalize" in issue.message


def test_target_inside_source_store_is_rejected(tmp_path):
    source = _seed_checkpoint(tmp_path)
    target = source / "nested-import"

    inspection = inspect_checkpoint(source, "extract", 3, target)

    assert inspection.compatible is False
    assert "target_within_source" in _issue_codes(inspection)
    assert not target.exists()


def test_nested_checkpoint_catalog_is_rejected(tmp_path):
    source = _seed_checkpoint(tmp_path)
    snapshot = checkpoint_dir(source, "extract", 3)
    (snapshot / "_checkpoints").mkdir()

    inspection = inspect_checkpoint(source, "extract", 3, tmp_path / "imported")

    assert inspection.compatible is False
    assert "nested_checkpoint_catalog" in _issue_codes(inspection)


def test_unsupported_phase_is_rejected_without_path_traversal(tmp_path):
    source = _seed_checkpoint(tmp_path)
    inspection = inspect_checkpoint(source, "../extract", 3, tmp_path / "imported")
    assert inspection.compatible is False
    assert inspection.source_checkpoint is None
    assert "checkpoint_phase_invalid" in _issue_codes(inspection)
