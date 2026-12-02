import json
import zipfile
from pathlib import Path

import pytest

import living_evidence.tools.state.importer as importer_module
from living_evidence.tools.state.bundle import (
    BUNDLE_EXTENSION,
    BUNDLE_MANIFEST,
    BUNDLE_PAYLOAD_PREFIX,
    CheckpointBundleError,
    CheckpointExportError,
    export_checkpoint,
    extract_bundle_payload,
    inspect_bundle,
    list_bundle_paths,
)
from living_evidence.tools.state.checkpoint import checkpoint_dir, snapshot_store
from living_evidence.tools.state.importer import (
    CheckpointImportError,
    import_checkpoint_bundle,
    inspect_checkpoint_bundle,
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

NOW = "2026-10-18T17:00:00+00:00"


def _seed_checkpoint(tmp_path, *, phase="extract", version=4):
    store = tmp_path / "source-store"
    store.mkdir()
    (store / "studies").mkdir()
    (store / "claims").mkdir()
    (store / "fulltext").mkdir()
    (store / "studies" / "s_1.json").write_text(json.dumps({
        "study_id": "s_1", "extracted_schema_version": SCHEMA_VERSION,
    }), encoding="utf-8")
    (store / "claims" / "c_1.json").write_text(json.dumps({
        "claim_id": "c_1", "study_id": "s_1",
        "population": {"label": "adults"},
    }), encoding="utf-8")
    (store / "fulltext" / "s_1.txt").write_text(
        "Publicly available test full text.", encoding="utf-8")

    state = new_state(str(store), now=NOW, project_name="Portable GLP-1 evidence")
    state.protocol = Protocol(
        research_question="Do GLP-1 receptor agonists affect cancer outcomes?",
        picos=Picos(population="adults", intervention="GLP-1 receptor agonists",
                    comparator="control", outcome="cancer"),
        scope_string="GLP-1 receptor agonists and cancer outcomes",
    )
    state.phases["find"] = PhaseState(
        status=PhaseStatus.done, counts={"studies": 1}, last_run=NOW)
    state.phases["gate"] = PhaseState(
        status=PhaseStatus.done, counts={"accepted": 1}, last_run=NOW)
    state.phases["extract"] = PhaseState(
        status=PhaseStatus.done,
        counts={"studies_extracted": 1, "claims": 1}, last_run=NOW)
    save_state(state, store)
    record_checkpoint(state, phase, config={"model": "test"},
                      counts={"claims": 1}, now=NOW, version=version)
    snapshot_store(store, phase, version)
    save_state(state, store)
    return store


def _rewrite_bundle(source, target, transform):
    with zipfile.ZipFile(source, "r") as original, \
            zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as changed:
        for info in original.infolist():
            if info.is_dir():
                continue
            data = original.read(info.filename)
            name, data = transform(info.filename, data)
            changed.writestr(name, data)


def _codes(inspection):
    return {item.code for item in inspection.issues}


def test_export_creates_valid_portable_bundle(tmp_path):
    source = _seed_checkpoint(tmp_path)

    report = export_checkpoint(
        source, "extract", 4, output=tmp_path / "bundles", now=NOW,
        code_revision="test-revision", owner="Haoran",
    )

    bundle = report.bundle_path
    assert bundle.endswith(BUNDLE_EXTENSION)
    assert report.exported is True
    assert report.validation.compatible is True
    assert report.manifest.source_store_name == "source-store"
    assert report.manifest.source_project_name == "Portable GLP-1 evidence"
    assert report.manifest.source_phase == "extract"
    assert report.manifest.source_version == 4
    assert report.manifest.next_stage == "fidelity"
    assert report.manifest.contains_fulltext is True
    assert report.manifest.code_revision == "test-revision"
    assert report.manifest.owner == "Haoran"
    assert report.manifest.scope_summary == \
        "GLP-1 receptor agonists and cancer outcomes"
    assert report.manifest.instruction is not None
    assert report.manifest.instruction.path.endswith("-instruction.md")
    assert report.manifest.file_count == len(report.manifest.files)
    assert report.manifest.total_bytes > 0
    assert report.bundle_sha256

    with zipfile.ZipFile(bundle, "r") as archive:
        names = set(archive.namelist())
    assert BUNDLE_MANIFEST in names
    assert report.manifest.instruction.path in names
    assert f"{BUNDLE_PAYLOAD_PREFIX}state.json" in names
    assert f"{BUNDLE_PAYLOAD_PREFIX}claims/c_1.json" in names
    assert not any(name.startswith(f"{BUNDLE_PAYLOAD_PREFIX}_checkpoints/")
                   for name in names)
    with zipfile.ZipFile(bundle, "r") as archive:
        instruction = archive.read(report.manifest.instruction.path).decode("utf-8")
    assert "| Owner | Haoran |" in instruction
    assert "| Stage | Extract |" in instruction
    assert "| Source store | `source-store` |" in instruction
    assert "checkpoint-bundle-import" in instruction


def test_default_bundle_root_is_fixed_exchange_directory(tmp_path, monkeypatch):
    source = _seed_checkpoint(tmp_path)
    monkeypatch.chdir(tmp_path)

    report = export_checkpoint(source, "extract", 4, now=NOW)

    assert report.bundle_path.startswith(str((tmp_path / "checkpoint-bundles").resolve()))
    assert Path(report.bundle_path).is_file()
    assert list_bundle_paths() == [Path(report.bundle_path)]


def test_bundle_payload_extracts_with_identical_checksums(tmp_path):
    source = _seed_checkpoint(tmp_path)
    report = export_checkpoint(source, "extract", 4, output=tmp_path / "bundles", now=NOW)
    destination = tmp_path / "payload-copy"

    extract_bundle_payload(report.bundle_path, destination)

    for item in report.manifest.files:
        copied = destination.joinpath(*item.path.split("/"))
        assert copied.is_file()
        assert copied.stat().st_size == item.size
    assert inspect_bundle(report.bundle_path).actual_content_sha256 == \
        report.manifest.content_sha256


def test_bundle_import_creates_rebased_store_and_bundle_lineage(tmp_path):
    source = _seed_checkpoint(tmp_path)
    exported = export_checkpoint(
        source, "extract", 4, output=tmp_path / "bundles", now=NOW)
    target = tmp_path / "imported-store"

    dry_run = inspect_checkpoint_bundle(exported.bundle_path, target)
    assert dry_run.compatible is True
    assert dry_run.source_kind == "bundle"
    assert dry_run.next_stage == "fidelity"
    assert dry_run.bundle_sha256 == exported.bundle_sha256

    imported = import_checkpoint_bundle(
        exported.bundle_path, target, project_name="Imported portable project", now=NOW)

    assert imported.imported is True
    state = load_state(target)
    assert state.store_path == str(target.resolve())
    assert state.project_name == "Imported portable project"
    assert [(item.phase, item.version) for item in state.checkpoints] == [("extract", 1)]
    assert state.active_checkpoints == {"extract": 1}
    assert any(item.kind == "checkpoint-bundle-import" for item in state.lineage)
    assert (checkpoint_dir(target, "extract", 1) / "state.json").is_file()
    assert (target / imported.audit_report).is_file()
    checkpoint_config = state.checkpoints[0].config
    assert checkpoint_config["bundle_sha256"] == exported.bundle_sha256

    for relative in ("claims/c_1.json", "studies/s_1.json", "fulltext/s_1.txt"):
        source_file = checkpoint_dir(source, "extract", 4).joinpath(*relative.split("/"))
        target_file = target.joinpath(*relative.split("/"))
        assert source_file.read_bytes() == target_file.read_bytes()


def test_bundle_import_dry_run_does_not_create_store(tmp_path):
    source = _seed_checkpoint(tmp_path)
    exported = export_checkpoint(source, "extract", 4, output=tmp_path / "bundles", now=NOW)
    target = tmp_path / "dry-run-store"

    report = import_checkpoint_bundle(exported.bundle_path, target, dry_run=True)

    assert report.dry_run is True
    assert report.imported is False
    assert report.inspection.compatible is True
    assert not target.exists()


def test_export_refuses_existing_bundle_target(tmp_path):
    source = _seed_checkpoint(tmp_path)
    target = tmp_path / f"fixed{BUNDLE_EXTENSION}"
    target.write_bytes(b"preserve")

    with pytest.raises(CheckpointExportError, match="already exists"):
        export_checkpoint(source, "extract", 4, output=target, now=NOW)
    assert target.read_bytes() == b"preserve"


def test_export_refuses_target_inside_source_store(tmp_path):
    source = _seed_checkpoint(tmp_path)
    target = source / "exports" / f"inside{BUNDLE_EXTENSION}"

    with pytest.raises(CheckpointExportError, match="outside the source store"):
        export_checkpoint(source, "extract", 4, output=target, now=NOW)
    assert not target.exists()


def test_export_refuses_sensitive_configuration_file(tmp_path):
    source = _seed_checkpoint(tmp_path)
    snapshot = checkpoint_dir(source, "extract", 4)
    (snapshot / "config.json").write_text('{"api_key":"secret"}', encoding="utf-8")

    with pytest.raises(CheckpointExportError) as caught:
        export_checkpoint(source, "extract", 4, output=tmp_path / "bundles", now=NOW)
    assert {item.code for item in caught.value.issues} == {"sensitive_path_forbidden"}


def test_payload_tampering_is_detected_before_import(tmp_path):
    source = _seed_checkpoint(tmp_path)
    exported = export_checkpoint(source, "extract", 4, output=tmp_path / "bundles", now=NOW)
    tampered = tmp_path / f"tampered{BUNDLE_EXTENSION}"

    def transform(name, data):
        if name == f"{BUNDLE_PAYLOAD_PREFIX}claims/c_1.json":
            data += b"\n"
        return name, data

    _rewrite_bundle(exported.bundle_path, tampered, transform)
    inspection = inspect_bundle(tampered)
    assert inspection.compatible is False
    assert "payload_checksum_mismatch" in _codes(inspection)

    target = tmp_path / "blocked-import"
    with pytest.raises(CheckpointImportError):
        import_checkpoint_bundle(tampered, target)
    assert not target.exists()


def test_instruction_tampering_is_detected_before_import(tmp_path):
    source = _seed_checkpoint(tmp_path)
    exported = export_checkpoint(
        source, "extract", 4, output=tmp_path / "bundles", now=NOW,
        owner="Haoran",
    )
    tampered = tmp_path / f"instruction-tampered{BUNDLE_EXTENSION}"

    def transform(name, data):
        if name == exported.manifest.instruction.path:
            data += b"\nchanged\n"
        return name, data

    _rewrite_bundle(exported.bundle_path, tampered, transform)
    inspection = inspect_bundle(tampered)
    assert inspection.compatible is False
    assert "instruction_size_mismatch" in _codes(inspection)
    assert "instruction_checksum_mismatch" in _codes(inspection)


def test_undeclared_root_document_is_rejected(tmp_path):
    source = _seed_checkpoint(tmp_path)
    exported = export_checkpoint(source, "extract", 4, output=tmp_path / "bundles", now=NOW)
    unexpected = tmp_path / f"unexpected-root{BUNDLE_EXTENSION}"

    with zipfile.ZipFile(exported.bundle_path, "r") as original, \
            zipfile.ZipFile(unexpected, "w", compression=zipfile.ZIP_DEFLATED) as changed:
        for info in original.infolist():
            if not info.is_dir():
                changed.writestr(info.filename, original.read(info.filename))
        changed.writestr("notes.md", "undeclared")

    inspection = inspect_bundle(unexpected)
    assert inspection.compatible is False
    assert "unexpected_archive_entry" in _codes(inspection)


def test_legacy_bundle_without_instruction_remains_compatible(tmp_path):
    source = _seed_checkpoint(tmp_path)
    exported = export_checkpoint(source, "extract", 4, output=tmp_path / "bundles", now=NOW)
    legacy = tmp_path / f"legacy{BUNDLE_EXTENSION}"

    with zipfile.ZipFile(exported.bundle_path, "r") as original, \
            zipfile.ZipFile(legacy, "w", compression=zipfile.ZIP_DEFLATED) as changed:
        for info in original.infolist():
            if info.is_dir() or info.filename == exported.manifest.instruction.path:
                continue
            data = original.read(info.filename)
            if info.filename == BUNDLE_MANIFEST:
                value = json.loads(data)
                value.pop("instruction", None)
                value.pop("owner", None)
                value.pop("scope_summary", None)
                data = json.dumps(value).encode("utf-8")
            changed.writestr(info.filename, data)

    inspection = inspect_bundle(legacy)
    assert inspection.compatible is True
    assert inspection.manifest.instruction is None


def test_manifest_protocol_tampering_is_detected_against_payload_state(tmp_path):
    source = _seed_checkpoint(tmp_path)
    exported = export_checkpoint(source, "extract", 4, output=tmp_path / "bundles", now=NOW)
    tampered = tmp_path / f"manifest-tampered{BUNDLE_EXTENSION}"

    def transform(name, data):
        if name == BUNDLE_MANIFEST:
            value = json.loads(data)
            value["protocol_sha256"] = "0" * 64
            data = json.dumps(value).encode("utf-8")
        return name, data

    _rewrite_bundle(exported.bundle_path, tampered, transform)
    inspection = inspect_bundle(tampered)
    assert inspection.compatible is False
    assert "payload_protocol_mismatch" in _codes(inspection)


def test_unsafe_archive_path_is_detected(tmp_path):
    source = _seed_checkpoint(tmp_path)
    exported = export_checkpoint(source, "extract", 4, output=tmp_path / "bundles", now=NOW)
    unsafe = tmp_path / f"unsafe{BUNDLE_EXTENSION}"

    with zipfile.ZipFile(exported.bundle_path, "r") as original, \
            zipfile.ZipFile(unsafe, "w", compression=zipfile.ZIP_DEFLATED) as changed:
        for info in original.infolist():
            if not info.is_dir():
                changed.writestr(info.filename, original.read(info.filename))
        changed.writestr(f"{BUNDLE_PAYLOAD_PREFIX}../escape.txt", "escape")

    inspection = inspect_bundle(unsafe)
    assert inspection.compatible is False
    assert "unsafe_payload_path" in _codes(inspection)


def test_nested_checkpoint_catalog_in_bundle_is_detected(tmp_path):
    source = _seed_checkpoint(tmp_path)
    exported = export_checkpoint(source, "extract", 4, output=tmp_path / "bundles", now=NOW)
    unsafe = tmp_path / f"nested-catalog{BUNDLE_EXTENSION}"

    with zipfile.ZipFile(exported.bundle_path, "r") as original, \
            zipfile.ZipFile(unsafe, "w", compression=zipfile.ZIP_DEFLATED) as changed:
        for info in original.infolist():
            if not info.is_dir():
                changed.writestr(info.filename, original.read(info.filename))
        changed.writestr(f"{BUNDLE_PAYLOAD_PREFIX}_checkpoints/find/v1/state.json", "{}")

    inspection = inspect_bundle(unsafe)
    assert inspection.compatible is False
    assert "nested_checkpoint_catalog" in _codes(inspection)


def test_bundle_import_failure_cleans_temporary_store(tmp_path, monkeypatch):
    source = _seed_checkpoint(tmp_path)
    exported = export_checkpoint(source, "extract", 4, output=tmp_path / "bundles", now=NOW)
    target = tmp_path / "imported-store"

    def fail_snapshot(*_args, **_kwargs):
        raise RuntimeError("simulated local checkpoint failure")

    monkeypatch.setattr(importer_module, "snapshot_store", fail_snapshot)
    with pytest.raises(RuntimeError, match="simulated local checkpoint failure"):
        import_checkpoint_bundle(exported.bundle_path, target, now=NOW)
    assert not target.exists()
    assert not list(tmp_path.glob(".imported-store.importing-*"))


def test_extract_rejects_invalid_bundle_without_creating_directory(tmp_path):
    invalid = tmp_path / f"invalid{BUNDLE_EXTENSION}"
    invalid.write_bytes(b"not a zip file")
    destination = tmp_path / "payload"

    with pytest.raises(CheckpointBundleError):
        extract_bundle_payload(invalid, destination)
    assert not destination.exists()


def test_restoring_a_checkpoint_does_not_rewind_the_budget(tmp_path):
    # The snapshot was taken before any money was recorded. Restoring it must
    # not hand the project its spent budget back.
    from living_evidence.tools.state.checkpoint import restore_checkpoint
    store = _seed_checkpoint(tmp_path)
    state = load_state(store)
    state.budget_usd = 50.0
    state.spend_usd = {"find": 3.0, "extract": 45.0}
    save_state(state, store)

    restore_checkpoint(store, "extract", 4)

    restored = load_state(store)
    assert restored.budget_usd == 50.0
    assert restored.spend_usd == {"find": 3.0, "extract": 45.0}


def test_an_imported_project_starts_with_no_spend_and_no_budget(tmp_path):
    # Spend belongs to the project that paid it, not to a copy made from its bundle.
    source = _seed_checkpoint(tmp_path)
    state = load_state(source)
    state.budget_usd = 50.0
    state.spend_usd = {"extract": 45.0}
    save_state(state, source)
    record_checkpoint(state, "extract", config={}, counts={}, now=NOW, version=5)
    snapshot_store(source, "extract", 5)
    save_state(state, source)
    exported = export_checkpoint(source, "extract", 5, output=tmp_path / "bundles", now=NOW)

    target = tmp_path / "imported-store"
    import_checkpoint_bundle(exported.bundle_path, target, now=NOW)

    imported = load_state(target)
    assert imported.spend_usd == {} and imported.budget_usd is None
