"""Validated import of a historical checkpoint into a new project store.

The import service is intentionally shared by the CLI and Web interface.  It
inspects an immutable checkpoint snapshot, reports compatibility and
completeness, then creates a self-contained target store with rebased state,
local checkpoint metadata, and import lineage.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Literal

from pydantic import BaseModel, Field

from living_evidence.tools.normalize.resilience import (
    NormalizationGateError,
    require_normalization_completion,
)
from living_evidence.tools.state.checkpoint import checkpoint_dir, snapshot_store
from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import (
    Checkpoint,
    LineageEvent,
    PhaseStatus,
    ProjectState,
    SCHEMA_VERSION,
    record_checkpoint,
)

IMPORT_REPORT_SCHEMA_VERSION = 1
_PHASE_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")

# Checkpoint names are part of the existing command-line and Web workflows.
# The state phase is the ledger entry that establishes completeness.
_PHASE_TO_STATE: dict[str, str | None] = {
    "protocol": None,
    "find": "find",
    "extract": "extract",
    "ingest": "extract",
    "review": "review",
    "reviews-import": "review",
    "normalize": "normalize",
    "canonicalize": "aggregate",
    "aggregate": "aggregate",
    "mismatch": "mismatch",
    "fidelity": "fidelity",
    # The synthesis path: coded, labelled and synthesised, with its dashboard.
    "dashboard": "aggregate",
}

_NEXT_STAGE = {
    "protocol": "find",
    "find": "extract",
    "extract": "fidelity",
    "ingest": "fidelity",
    "review": "fidelity",
    "reviews-import": "fidelity",
    "normalize": "canonicalize",
    "canonicalize": "mismatch",
    "aggregate": "mismatch",
    "mismatch": "dashboard",
    "fidelity": "normalize",
    "dashboard": "refresh",
}

_STATE_STAGE_ORDER = {
    "find": 1,
    "extract": 2,
    "review": 2,
    "fidelity": 3,
    "normalize": 4,
    "aggregate": 5,
    "mismatch": 6,
}


class ImportIssue(BaseModel):
    """One machine-readable validation finding."""

    severity: Literal["error", "warning", "info"]
    code: str
    message: str
    path: str | None = None


class ManifestEntry(BaseModel):
    """One regular file in the source checkpoint manifest."""

    path: str
    size: int
    sha256: str


class CheckpointInspection(BaseModel):
    """Read-only result used by dry-run, CLI, and Web preview."""

    report_schema_version: int = IMPORT_REPORT_SCHEMA_VERSION
    source_kind: Literal["store_checkpoint", "bundle"] = "store_checkpoint"
    source_store: str
    source_checkpoint: str | None
    source_phase: str
    source_version: int
    target_store: str | None
    source_checkpoint_timestamp: str | None = None
    bundle_path: str | None = None
    bundle_sha256: str | None = None
    source_project_name: str | None = None
    source_store_path_recorded: str | None = None
    protocol_sha256: str | None = None
    phase_state: str | None = None
    selected_phase_complete: bool = False
    downstream_ready: bool = False
    next_stage: str | None = None
    requires_reextract: bool = False
    compatible: bool = False
    extraction_schema_versions: list[int] = Field(default_factory=list)
    checkpoint_counts: dict[str, object] = Field(default_factory=dict)
    file_count: int = 0
    total_bytes: int = 0
    content_sha256: str | None = None
    manifest: list[ManifestEntry] = Field(default_factory=list)
    issues: list[ImportIssue] = Field(default_factory=list)


class CheckpointImportReport(BaseModel):
    """Persistent audit report for a dry-run or completed import."""

    report_schema_version: int = IMPORT_REPORT_SCHEMA_VERSION
    import_id: str
    dry_run: bool
    imported: bool
    imported_at: str | None = None
    inspection: CheckpointInspection
    target_checkpoint_phase: str | None = None
    target_checkpoint_version: int | None = None
    audit_report: str | None = None


class CheckpointImportError(RuntimeError):
    """Raised when a checkpoint cannot be safely imported."""

    def __init__(self, inspection: CheckpointInspection):
        self.inspection = inspection
        errors = [issue.message for issue in inspection.issues if issue.severity == "error"]
        super().__init__("; ".join(errors) or "checkpoint import validation failed")


def _add_issue(issues: list[ImportIssue], severity: Literal["error", "warning", "info"],
               code: str, message: str, path: Path | None = None) -> None:
    issues.append(ImportIssue(
        severity=severity,
        code=code,
        message=message,
        path=str(path) if path is not None else None,
    ))


def _resolve(path: str | Path) -> Path:
    return Path(path).expanduser().resolve(strict=False)


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
    except ValueError:
        return False
    return True


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _build_manifest(root: Path, issues: list[ImportIssue]) -> tuple[list[ManifestEntry], int, str]:
    entries: list[ManifestEntry] = []
    total_bytes = 0
    aggregate = hashlib.sha256()
    try:
        paths = sorted(root.rglob("*"), key=lambda item: item.relative_to(root).as_posix())
    except OSError as exc:
        _add_issue(issues, "error", "checkpoint_scan_failed",
                   f"Checkpoint files could not be enumerated: {exc}", root)
        return entries, total_bytes, aggregate.hexdigest()

    for path in paths:
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            _add_issue(issues, "error", "symlink_not_allowed",
                       "Checkpoint snapshots must contain only local regular files and directories.",
                       path)
            continue
        if path.is_dir():
            continue
        if not path.is_file():
            _add_issue(issues, "error", "special_file_not_allowed",
                       "Checkpoint snapshots must contain only regular files and directories.",
                       path)
            continue
        try:
            size = path.stat().st_size
            file_sha = _hash_file(path)
        except OSError as exc:
            _add_issue(issues, "error", "checkpoint_file_unreadable",
                       f"Checkpoint file could not be read: {exc}", path)
            continue
        entries.append(ManifestEntry(path=relative, size=size, sha256=file_sha))
        total_bytes += size
        aggregate.update(relative.encode("utf-8"))
        aggregate.update(b"\0")
        aggregate.update(str(size).encode("ascii"))
        aggregate.update(b"\0")
        aggregate.update(file_sha.encode("ascii"))
        aggregate.update(b"\n")
    return entries, total_bytes, aggregate.hexdigest()


def _protocol_sha256(state: ProjectState) -> str | None:
    if state.protocol is None:
        return None
    value = state.protocol.model_dump(mode="json")
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False,
                     separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _find_checkpoint_metadata(source_store: Path, snapshot_state: ProjectState,
                              phase: str, version: int) -> Checkpoint | None:
    candidates: list[ProjectState] = []
    try:
        candidates.append(load_state(source_store))
    except (FileNotFoundError, OSError, ValueError):
        pass
    candidates.append(snapshot_state)
    for state in candidates:
        match = next((item for item in state.checkpoints
                      if item.phase == phase and item.version == version), None)
        if match is not None:
            return match
    return None


def _positive_count(state: ProjectState, phase: str, keys: tuple[str, ...]) -> int:
    phase_state = state.phases.get(phase)
    if phase_state is None:
        return 0
    return max((int(phase_state.counts.get(key, 0) or 0) for key in keys), default=0)


def _check_artifacts(snapshot: Path, state: ProjectState, state_phase: str | None,
                     issues: list[ImportIssue]) -> None:
    if state.protocol is None:
        _add_issue(issues, "error", "protocol_missing",
                   "The checkpoint has no frozen protocol.", snapshot / "state.json")

    study_count = max(
        _positive_count(state, "find", ("studies",)),
        _positive_count(state, "gate", ("accepted", "queued", "flagged")),
        _positive_count(state, "extract", ("studies_extracted",)),
    )
    if study_count > 0 and not (snapshot / "studies").is_dir():
        _add_issue(issues, "error", "studies_directory_missing",
                   f"The ledger records {study_count} studies but the studies directory is missing.",
                   snapshot / "studies")

    claim_count = _positive_count(state, "extract", ("claims",))
    if claim_count > 0 and not (snapshot / "claims").is_dir():
        _add_issue(issues, "error", "claims_directory_missing",
                   f"The ledger records {claim_count} claims but the claims directory is missing.",
                   snapshot / "claims")

    if state_phase is not None and state_phase not in state.phases:
        _add_issue(issues, "warning", "phase_state_missing",
                   f"The checkpoint has no ledger entry for the {state_phase} phase.",
                   snapshot / "state.json")


def _study_schema_versions(snapshot: Path, issues: list[ImportIssue]) -> tuple[list[int], int]:
    versions: set[int] = set()
    missing_versions = 0
    studies = snapshot / "studies"
    if not studies.is_dir():
        return [], missing_versions

    # Only studies that contributed extracted claims require an extraction
    # schema.  Accepted studies can remain in the store with no claims when
    # full text was unavailable or failed an access/identity check.  Treating
    # those records as legacy extraction output incorrectly sends a valid
    # downstream checkpoint back to Extract.
    claim_study_ids: set[str] = set()
    claims = snapshot / "claims"
    if claims.is_dir():
        for claim_path in sorted(claims.glob("*.json")):
            try:
                claim_value = json.loads(claim_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                _add_issue(issues, "error", "claim_json_invalid",
                           f"Claim JSON could not be read: {exc}", claim_path)
                continue
            study_id = claim_value.get("study_id") if isinstance(claim_value, dict) else None
            if isinstance(study_id, str) and study_id:
                claim_study_ids.add(study_id)

    for path in sorted(studies.glob("*.json")):
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            _add_issue(issues, "error", "study_json_invalid",
                       f"Study JSON could not be read: {exc}", path)
            continue
        version = value.get("extracted_schema_version") if isinstance(value, dict) else None
        if version is None:
            study_id = value.get("study_id") if isinstance(value, dict) else None
            if isinstance(study_id, str) and study_id in claim_study_ids:
                missing_versions += 1
            continue
        try:
            versions.add(int(version))
        except (TypeError, ValueError):
            _add_issue(issues, "error", "extraction_schema_invalid",
                       "The study extraction schema version is not an integer.", path)
    return sorted(versions), missing_versions


def inspect_checkpoint(source_store: str | Path, phase: str, version: int,
                       target_store: str | Path | None = None) -> CheckpointInspection:
    """Inspect one source checkpoint without changing source or target."""
    source_input = Path(source_store).expanduser()
    target_input = Path(target_store).expanduser() if target_store is not None else None
    source_input_is_symlink = source_input.is_symlink()
    target_input_is_symlink = target_input.is_symlink() if target_input is not None else False
    source = _resolve(source_input)
    target = _resolve(target_input) if target_input is not None else None
    issues: list[ImportIssue] = []
    source_checkpoint: Path | None = None

    if not _PHASE_PATTERN.fullmatch(phase or ""):
        _add_issue(issues, "error", "checkpoint_phase_invalid",
                   "Checkpoint phase must contain only letters, digits, underscores, or hyphens.")
    elif phase not in _PHASE_TO_STATE:
        _add_issue(issues, "error", "checkpoint_phase_unsupported",
                   f"Checkpoint phase '{phase}' has no import compatibility policy.")
    elif not isinstance(version, int) or isinstance(version, bool) or version < 1:
        _add_issue(issues, "error", "checkpoint_version_invalid",
                   "Checkpoint version must be a positive integer.")
    else:
        checkpoint_input = checkpoint_dir(source, phase, version)
        if checkpoint_input.is_symlink():
            _add_issue(issues, "error", "checkpoint_symlink",
                       "Checkpoint directory must be a concrete directory.", checkpoint_input)
        source_checkpoint = checkpoint_input.resolve(strict=False)

    if not source.is_dir():
        _add_issue(issues, "error", "source_store_missing",
                   "Source store directory does not exist.", source)
    elif source_input_is_symlink:
        _add_issue(issues, "error", "source_store_symlink",
                   "Source store must be a concrete directory.", source)

    if target is not None:
        if target.exists() or target_input_is_symlink:
            _add_issue(issues, "error", "target_store_exists",
                       "Target store already exists; imports create a new store.", target)
        if target == source or _is_within(target, source):
            _add_issue(issues, "error", "target_within_source",
                       "Target store must be outside the source store.", target)

    if source_checkpoint is None:
        return CheckpointInspection(
            source_store=str(source), source_checkpoint=None, source_phase=phase,
            source_version=version, target_store=str(target) if target is not None else None,
            compatible=False,
            issues=issues,
        )
    if not source_checkpoint.is_dir():
        _add_issue(issues, "error", "checkpoint_missing",
                   f"Checkpoint {phase} v{version} does not exist.", source_checkpoint)
        return CheckpointInspection(
            source_store=str(source), source_checkpoint=str(source_checkpoint),
            source_phase=phase, source_version=version,
            target_store=str(target) if target is not None else None,
            compatible=False, issues=issues,
        )
    nested_catalog = source_checkpoint / "_checkpoints"
    if nested_catalog.exists() or nested_catalog.is_symlink():
        _add_issue(issues, "error", "nested_checkpoint_catalog",
                   "A portable checkpoint snapshot cannot contain a nested _checkpoints catalog.",
                   nested_catalog)
    manifest, total_bytes, content_sha = _build_manifest(source_checkpoint, issues)
    state_file = source_checkpoint / "state.json"
    if not state_file.is_file():
        _add_issue(issues, "error", "state_missing",
                   "Checkpoint is missing state.json.", state_file)
        return CheckpointInspection(
            source_store=str(source), source_checkpoint=str(source_checkpoint),
            source_phase=phase, source_version=version,
            target_store=str(target) if target is not None else None,
            compatible=False, file_count=len(manifest), total_bytes=total_bytes,
            content_sha256=content_sha, manifest=manifest, issues=issues,
        )

    try:
        state = load_state(source_checkpoint)
    except (OSError, ValueError) as exc:
        _add_issue(issues, "error", "state_invalid",
                   f"Checkpoint state.json is invalid: {exc}", state_file)
        return CheckpointInspection(
            source_store=str(source), source_checkpoint=str(source_checkpoint),
            source_phase=phase, source_version=version,
            target_store=str(target) if target is not None else None,
            compatible=False, file_count=len(manifest), total_bytes=total_bytes,
            content_sha256=content_sha, manifest=manifest, issues=issues,
        )

    state_phase = _PHASE_TO_STATE.get(phase)
    _check_artifacts(source_checkpoint, state, state_phase, issues)
    checkpoint = _find_checkpoint_metadata(source, state, phase, version)
    if checkpoint is None:
        _add_issue(issues, "warning", "checkpoint_metadata_missing",
                   "The physical checkpoint has no matching catalog entry; import will rebuild it.",
                   source_checkpoint)

    schema_versions, missing_schema_versions = _study_schema_versions(source_checkpoint, issues)
    future_versions = [item for item in schema_versions if item > SCHEMA_VERSION]
    old_versions = [item for item in schema_versions if item < SCHEMA_VERSION]
    requires_reextract = bool(old_versions)
    if future_versions:
        _add_issue(issues, "error", "extraction_schema_too_new",
                   "Checkpoint extraction data was created by a newer schema version: "
                   f"{future_versions}; current version is {SCHEMA_VERSION}.")
    if old_versions:
        _add_issue(issues, "warning", "extraction_schema_outdated",
                   "Some studies use an older extraction schema and should resume at Extract: "
                   f"{old_versions}; current version is {SCHEMA_VERSION}.")

    phase_state: str | None = None
    selected_complete = False
    if phase == "protocol":
        selected_complete = state.protocol is not None
        phase_state = "done" if selected_complete else "blocked"
    elif state_phase is not None:
        ledger_phase = state.phases.get(state_phase)
        if ledger_phase is not None:
            phase_state = ledger_phase.status.value
            selected_complete = ledger_phase.status == PhaseStatus.done
        if not selected_complete:
            _add_issue(issues, "warning", "selected_phase_incomplete",
                       f"The selected {state_phase} phase is {phase_state or 'missing'}; "
                       "the imported store will resume from that phase.")

    stage_order = _STATE_STAGE_ORDER.get(state_phase or "", 0)
    claim_count = _positive_count(state, "extract", ("claims",))
    if stage_order >= _STATE_STAGE_ORDER["extract"] and claim_count > 0 \
            and missing_schema_versions:
        requires_reextract = True
        _add_issue(issues, "warning", "extraction_schema_missing",
                   f"{missing_schema_versions} study records have no extraction schema version; "
                   "resume at Extract before downstream processing.")

    normalization_gate_passed = True
    if phase == "dashboard":
        # The synthesis path replaces the older normalization gate.
        if not (source_checkpoint / "synthesis" / "synthesis.json").is_file():
            _add_issue(issues, "error", "dashboard_synthesis_missing",
                       "A dashboard checkpoint must hold synthesis/synthesis.json.",
                       source_checkpoint / "synthesis")
    elif stage_order >= _STATE_STAGE_ORDER["normalize"]:
        try:
            require_normalization_completion(source_checkpoint)
        except NormalizationGateError as exc:
            normalization_gate_passed = False
            _add_issue(issues, "warning", "normalization_gate_incomplete",
                       f"Normalization is not ready for downstream use: {exc}. Resume at Normalize.",
                       source_checkpoint / "normalization-completion.json")

    if requires_reextract:
        next_stage = "extract"
    elif not selected_complete:
        next_stage = state_phase or phase
    elif not normalization_gate_passed:
        next_stage = "normalize"
    else:
        next_stage = _NEXT_STAGE.get(phase)

    downstream_ready = selected_complete and not requires_reextract and normalization_gate_passed
    compatible = not any(issue.severity == "error" for issue in issues)
    return CheckpointInspection(
        source_store=str(source), source_checkpoint=str(source_checkpoint),
        source_phase=phase, source_version=version,
        target_store=str(target) if target is not None else None,
        source_checkpoint_timestamp=checkpoint.timestamp if checkpoint is not None else None,
        source_project_name=state.project_name,
        source_store_path_recorded=state.store_path,
        protocol_sha256=_protocol_sha256(state), phase_state=phase_state,
        selected_phase_complete=selected_complete, downstream_ready=downstream_ready,
        next_stage=next_stage, requires_reextract=requires_reextract,
        compatible=compatible, extraction_schema_versions=schema_versions,
        checkpoint_counts=dict(checkpoint.counts) if checkpoint is not None else {},
        file_count=len(manifest), total_bytes=total_bytes,
        content_sha256=content_sha, manifest=manifest, issues=issues,
    )


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _import_counts(state: ProjectState, inspection: CheckpointInspection) -> dict[str, object]:
    if inspection.checkpoint_counts:
        return dict(inspection.checkpoint_counts)
    state_phase = _PHASE_TO_STATE.get(inspection.source_phase)
    if state_phase and state_phase in state.phases:
        return dict(state.phases[state_phase].counts)
    return {}


def _materialize_import(inspection: CheckpointInspection, *,
                        populate: Callable[[Path], None],
                        project_name: str | None, dry_run: bool,
                        now: str | None) -> CheckpointImportReport:
    """Create the target store from a validated snapshot-population callback."""
    import_id = uuid.uuid4().hex
    if not inspection.compatible:
        raise CheckpointImportError(inspection)
    if dry_run:
        return CheckpointImportReport(
            import_id=import_id, dry_run=True, imported=False, inspection=inspection,
        )

    if inspection.target_store is None:
        raise ValueError("target store is required for materialization")
    target = Path(inspection.target_store)
    imported_at = now or _utc_now()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.parent / f".{target.name}.importing-{import_id}"
    if temporary.exists() or temporary.is_symlink():
        raise FileExistsError(f"temporary import path already exists: {temporary}")

    audit_relative = Path("_audit") / "imports" / f"{import_id}.json"
    try:
        populate(temporary)
        state = load_state(temporary)
        source_catalog = [item.model_dump(mode="json") for item in state.checkpoints]
        source_active = dict(state.active_checkpoints)

        state.store_path = str(target)
        if project_name is not None:
            state.project_name = project_name
        state.updated = imported_at
        state.checkpoints = []
        state.active_checkpoints = {}
        # Spend and budget belong to the project that paid, not to a copy of it.
        state.spend_usd = {}
        state.budget_usd = None
        import_kind = ("checkpoint-bundle-import" if inspection.source_kind == "bundle"
                       else "checkpoint-import")
        state.lineage.append(LineageEvent(
            date=imported_at,
            kind=import_kind,
            detail=json.dumps({
                "import_id": import_id,
                "source_kind": inspection.source_kind,
                "source_store": inspection.source_store,
                "source_phase": inspection.source_phase,
                "source_version": inspection.source_version,
                "bundle_path": inspection.bundle_path,
                "bundle_sha256": inspection.bundle_sha256,
                "source_content_sha256": inspection.content_sha256,
                "protocol_sha256": inspection.protocol_sha256,
                "source_checkpoint_catalog": source_catalog,
                "source_active_checkpoints": source_active,
                "next_stage": inspection.next_stage,
                "downstream_ready": inspection.downstream_ready,
                "validation_issue_codes": [issue.code for issue in inspection.issues],
            }, sort_keys=True),
        ))
        local_checkpoint = record_checkpoint(
            state,
            inspection.source_phase,
            config={
                "reason": ("checkpoint-bundle-import" if inspection.source_kind == "bundle"
                           else "historical-checkpoint-import"),
                "source_store": inspection.source_store,
                "source_phase": inspection.source_phase,
                "source_version": inspection.source_version,
                "bundle_sha256": inspection.bundle_sha256,
                "source_content_sha256": inspection.content_sha256,
                "protocol_sha256": inspection.protocol_sha256,
            },
            counts=_import_counts(state, inspection),
            now=imported_at,
            note="Imported historical checkpoint; local catalog rebased at version 1.",
            version=1,
        )
        save_state(state, temporary)

        report = CheckpointImportReport(
            import_id=import_id, dry_run=False, imported=True,
            imported_at=imported_at, inspection=inspection,
            target_checkpoint_phase=local_checkpoint.phase,
            target_checkpoint_version=local_checkpoint.version,
            audit_report=audit_relative.as_posix(),
        )
        audit_path = temporary / audit_relative
        audit_path.parent.mkdir(parents=True, exist_ok=True)
        audit_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")

        # The new local checkpoint contains the rebased state and its own audit
        # report.  snapshot_store excludes _checkpoints and prevents recursion.
        snapshot_store(temporary, local_checkpoint.phase, local_checkpoint.version)
        if target.exists() or target.is_symlink():
            raise FileExistsError(f"target store appeared during import: {target}")
        temporary.replace(target)
        return report
    except BaseException:
        if temporary.exists() or temporary.is_symlink():
            shutil.rmtree(temporary, ignore_errors=True)
        raise


def import_checkpoint(source_store: str | Path, phase: str, version: int,
                      target_store: str | Path, *, project_name: str | None = None,
                      dry_run: bool = False, now: str | None = None) -> CheckpointImportReport:
    """Validate and import a local checkpoint as a new, self-contained store.

    This direct-store entry remains available for local recovery and supplies
    the snapshot materialization used by the portable bundle workflow.
    """
    inspection = inspect_checkpoint(source_store, phase, version, target_store)
    source_checkpoint = Path(inspection.source_checkpoint or "")

    def populate(destination: Path) -> None:
        shutil.copytree(source_checkpoint, destination)

    return _materialize_import(
        inspection, populate=populate, project_name=project_name,
        dry_run=dry_run, now=now,
    )


def _inspection_from_bundle(validation, target_store: str | Path) -> CheckpointInspection:
    """Translate the portable bundle contract into the shared import contract."""
    from living_evidence.tools.state.bundle import BUNDLE_PAYLOAD_PREFIX

    target_input = Path(target_store).expanduser()
    target = target_input.resolve(strict=False)
    issues = [ImportIssue(
        severity=item.severity, code=item.code, message=item.message, path=item.path)
        for item in validation.issues]
    if target.exists() or target_input.is_symlink():
        _add_issue(issues, "error", "target_store_exists",
                   "Target store already exists; imports create a new store.", target)

    manifest = validation.manifest
    if manifest is None:
        return CheckpointInspection(
            source_kind="bundle", source_store="unknown", source_checkpoint=None,
            source_phase="unknown", source_version=0, target_store=str(target),
            bundle_path=validation.bundle_path,
            bundle_sha256=validation.bundle_sha256, compatible=False, issues=issues,
        )

    requires_reextract = manifest.requires_reextract
    next_stage = manifest.next_stage
    downstream_ready = manifest.downstream_ready
    if manifest.extraction_schema_versions and (
            manifest.exporter_extraction_schema_version < SCHEMA_VERSION or
            any(item < SCHEMA_VERSION for item in manifest.extraction_schema_versions)):
        requires_reextract = True
        downstream_ready = False
        next_stage = "extract"
        _add_issue(issues, "warning", "bundle_extraction_schema_outdated",
                   "Bundle extraction data should resume at Extract under the current schema.")

    compatible = validation.compatible and not any(
        item.severity == "error" for item in issues)
    return CheckpointInspection(
        source_kind="bundle",
        source_store=manifest.source_store_name,
        source_checkpoint=f"{validation.bundle_path}!/{BUNDLE_PAYLOAD_PREFIX.rstrip('/')}",
        source_phase=manifest.source_phase,
        source_version=manifest.source_version,
        target_store=str(target),
        source_checkpoint_timestamp=manifest.source_checkpoint_timestamp,
        bundle_path=validation.bundle_path,
        bundle_sha256=validation.bundle_sha256,
        source_project_name=manifest.source_project_name,
        protocol_sha256=manifest.protocol_sha256,
        phase_state=manifest.phase_state,
        selected_phase_complete=manifest.selected_phase_complete,
        downstream_ready=downstream_ready,
        next_stage=next_stage,
        requires_reextract=requires_reextract,
        compatible=compatible,
        extraction_schema_versions=manifest.extraction_schema_versions,
        checkpoint_counts=manifest.checkpoint_counts,
        file_count=manifest.file_count,
        total_bytes=manifest.total_bytes,
        content_sha256=manifest.content_sha256,
        manifest=[ManifestEntry(path=item.path, size=item.size, sha256=item.sha256)
                  for item in manifest.files],
        issues=issues,
    )


def inspect_checkpoint_bundle(bundle_path: str | Path,
                              target_store: str | Path) -> CheckpointInspection:
    """Dry-run a portable bundle against a proposed new store path."""
    from living_evidence.tools.state.bundle import inspect_bundle

    return _inspection_from_bundle(inspect_bundle(bundle_path), target_store)


def import_checkpoint_bundle(bundle_path: str | Path, target_store: str | Path, *,
                             project_name: str | None = None,
                             dry_run: bool = False,
                             now: str | None = None) -> CheckpointImportReport:
    """Validate and import a portable checkpoint bundle into a new store."""
    from living_evidence.tools.state.bundle import extract_bundle_payload, inspect_bundle

    validation = inspect_bundle(bundle_path)
    inspection = _inspection_from_bundle(validation, target_store)

    def populate(destination: Path) -> None:
        extract_bundle_payload(bundle_path, destination, inspection=validation)

    return _materialize_import(
        inspection, populate=populate, project_name=project_name,
        dry_run=dry_run, now=now,
    )
