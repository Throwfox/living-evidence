"""Portable checkpoint bundles shared by export and import workflows."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import uuid
import zipfile
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from living_evidence.tools.state.ledger import ProjectState, SCHEMA_VERSION

BUNDLE_FORMAT = "living-evidence-checkpoint"
BUNDLE_FORMAT_VERSION = 1
BUNDLE_EXTENSION = ".lecp.zip"
BUNDLE_MANIFEST = "manifest.json"
BUNDLE_PAYLOAD_PREFIX = "payload/"
DEFAULT_BUNDLE_ROOT = Path("checkpoint-bundles")
MAX_MANIFEST_BYTES = 16 * 1024 * 1024
MAX_INSTRUCTION_BYTES = 2 * 1024 * 1024
MAX_BUNDLE_UNCOMPRESSED_BYTES = 100 * 1024 * 1024 * 1024

_FORBIDDEN_NAMES = {
    ".env", ".env.local", ".env.production", "config.json", "credentials.json",
    "secrets.json", "service-account.json", "id_rsa", "id_ed25519",
}
_WINDOWS_RESERVED = {
    "con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}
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
    "dashboard": "aggregate",
}


class BundleIssue(BaseModel):
    severity: Literal["error", "warning", "info"]
    code: str
    message: str
    path: str | None = None


class BundleFile(BaseModel):
    path: str
    size: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class CheckpointBundleManifest(BaseModel):
    bundle_format: str = BUNDLE_FORMAT
    bundle_format_version: int = BUNDLE_FORMAT_VERSION
    bundle_id: str
    created_at: str
    exporter_version: str
    code_revision: str | None = None
    owner: str | None = None
    scope_summary: str | None = None
    content_profile: Literal["complete"] = "complete"
    source_store_name: str
    source_project_name: str | None = None
    source_phase: str
    source_version: int = Field(ge=1)
    source_checkpoint_timestamp: str | None = None
    phase_state: str | None = None
    selected_phase_complete: bool
    downstream_ready: bool
    next_stage: str | None = None
    protocol_sha256: str | None = None
    exporter_extraction_schema_version: int = SCHEMA_VERSION
    extraction_schema_versions: list[int] = Field(default_factory=list)
    requires_reextract: bool = False
    checkpoint_counts: dict[str, object] = Field(default_factory=dict)
    validation_issue_codes: list[str] = Field(default_factory=list)
    contains_fulltext: bool = False
    license_notice: str
    excluded_paths: list[str] = Field(default_factory=lambda: ["_checkpoints/"])
    file_count: int = Field(ge=0)
    total_bytes: int = Field(ge=0)
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    instruction: BundleFile | None = None
    files: list[BundleFile]


class CheckpointBundleInspection(BaseModel):
    report_schema_version: int = 1
    bundle_path: str
    bundle_sha256: str | None = None
    compatible: bool = False
    manifest: CheckpointBundleManifest | None = None
    actual_file_count: int = 0
    actual_total_bytes: int = 0
    actual_content_sha256: str | None = None
    issues: list[BundleIssue] = Field(default_factory=list)


class CheckpointExportReport(BaseModel):
    report_schema_version: int = 1
    export_id: str
    exported: bool
    exported_at: str
    source_store: str
    source_checkpoint: str
    bundle_path: str
    bundle_sha256: str
    manifest: CheckpointBundleManifest
    validation: CheckpointBundleInspection


class CheckpointExportError(RuntimeError):
    def __init__(self, message: str, *, issues: list[BundleIssue] | None = None):
        self.issues = issues or []
        super().__init__(message)


class CheckpointBundleError(RuntimeError):
    def __init__(self, inspection: CheckpointBundleInspection):
        self.inspection = inspection
        messages = [item.message for item in inspection.issues if item.severity == "error"]
        super().__init__("; ".join(messages) or "checkpoint bundle validation failed")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _add_issue(issues: list[BundleIssue], severity: Literal["error", "warning", "info"],
               code: str, message: str, path: str | Path | None = None) -> None:
    issues.append(BundleIssue(
        severity=severity, code=code, message=message,
        path=str(path) if path is not None else None,
    ))


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _content_sha(files: list[BundleFile]) -> str:
    digest = hashlib.sha256()
    for item in sorted(files, key=lambda value: value.path):
        digest.update(item.path.encode("utf-8"))
        digest.update(b"\0")
        digest.update(str(item.size).encode("ascii"))
        digest.update(b"\0")
        digest.update(item.sha256.encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()


def _protocol_sha256(state: ProjectState) -> str | None:
    if state.protocol is None:
        return None
    raw = json.dumps(
        state.protocol.model_dump(mode="json"), sort_keys=True,
        ensure_ascii=False, separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
    except ValueError:
        return False
    return True


def _safe_payload_path(value: str) -> bool:
    if not value or "\\" in value or "\0" in value:
        return False
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in ("", ".", "..") for part in path.parts):
        return False
    for part in path.parts:
        if ":" in part or part.endswith((" ", ".")):
            return False
        if part.split(".", 1)[0].casefold() in _WINDOWS_RESERVED:
            return False
    return True


def _forbidden_payload_path(value: str) -> bool:
    path = PurePosixPath(value)
    return any(part.casefold() in _FORBIDDEN_NAMES for part in path.parts)


def _slug(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", value.strip()).strip("-._")
    return cleaned[:80] or "checkpoint"


def _package_version() -> str:
    try:
        return metadata.version("living_evidence")
    except metadata.PackageNotFoundError:
        return "0.0.1"


def _default_bundle_name(project: str, phase: str, version: int, created_at: str) -> str:
    stamp = created_at.replace("-", "").replace(":", "").split(".", 1)[0]
    stamp = stamp.replace("+0000", "Z").replace("+00", "Z")
    return f"{_slug(project)}__{_slug(phase)}__v{version}__{stamp}{BUNDLE_EXTENSION}"


def _instruction_name(bundle_path: Path) -> str:
    name = bundle_path.name
    base = name[:-len(BUNDLE_EXTENSION)] if name.endswith(BUNDLE_EXTENSION) else name
    return f"{base}-instruction.md"


def _single_line(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.split()).strip()
    return cleaned or None


def _render_instruction(manifest: CheckpointBundleManifest, bundle_filename: str) -> bytes:
    """Build the human-readable handoff summary embedded in every bundle."""
    counts = manifest.checkpoint_counts
    gate = counts.get("completion_gate_passed")
    gate_label = "not recorded" if gate is None else ("passed" if gate else "blocked")
    reasons = counts.get("completion_gate_reasons", []) or []
    key_count_names = (
        "claims", "claims_coded", "fields_coded", "fields_attempted", "matched",
        "proposed_new", "explicit_unmapped", "missing", "invalid",
        "normalizer_unreachable", "pending_fields", "persistence_failures",
    )
    lines = [
        f"# Checkpoint bundle: {bundle_filename}",
        "",
        "## Identity",
        "",
        "| Item | Value |",
        "|---|---|",
        f"| Bundle file | `{bundle_filename}` |",
        f"| Scope | {manifest.scope_summary or 'Not recorded'} |",
        f"| Source project | {manifest.source_project_name or 'Not recorded'} |",
        f"| Source store | `{manifest.source_store_name}` |",
        f"| Stage | {manifest.source_phase.title()} |",
        f"| Source checkpoint | `{manifest.source_phase}/v{manifest.source_version}` |",
        f"| Owner | {manifest.owner or 'Not recorded'} |",
        f"| Created | {manifest.created_at} |",
        f"| Recommended resume stage | {manifest.next_stage or 'Workflow complete'} |",
        f"| Recorded phase state | {manifest.phase_state or 'Not recorded'} |",
        f"| Completion Gate | {gate_label} |",
        f"| Payload files | {manifest.file_count:,} |",
        f"| Payload bytes | {manifest.total_bytes:,} |",
        f"| Aggregate payload SHA-256 | `{manifest.content_sha256}` |",
        f"| Contains full text | {'Yes' if manifest.contains_fulltext else 'No'} |",
        "",
        "## Completion Gate",
        "",
    ]
    if reasons:
        lines.extend(f"- {reason}" for reason in reasons)
    else:
        lines.append(f"- Status: {gate_label}")
    selected_counts = [(name, counts[name]) for name in key_count_names if name in counts]
    if selected_counts:
        lines.extend(["", "## Key checkpoint counts", "", "| Metric | Value |", "|---|---:|"])
        lines.extend(f"| `{name}` | {value} |" for name, value in selected_counts)
    lines.extend([
        "",
        "## Validation and import",
        "",
        "```text",
        f'living-evidence checkpoint-bundle-inspect "{bundle_filename}" --target-store "<new-store>"',
        f'living-evidence checkpoint-bundle-import "{bundle_filename}" --target-store "<new-store>" --project-name "<project-name>"',
        "```",
        "",
        "The importer validates the manifest, instruction file, payload paths, file sizes,",
        "per-file SHA-256 checksums, aggregate payload checksum, protocol identity, phase",
        "state, and extraction schema before creating the new store.",
        "",
        "## Access and sharing",
        "",
        manifest.license_notice,
        "",
        "Treat this bundle as an immutable artifact and verify its archive SHA-256 after",
        "transfer against the value supplied through the delivery channel.",
        "",
    ])
    return "\n".join(lines).encode("utf-8")


def _output_path(output: str | Path | None, *, project: str, phase: str,
                 version: int, created_at: str) -> Path:
    base = Path(output) if output is not None else DEFAULT_BUNDLE_ROOT
    if base.name.endswith(BUNDLE_EXTENSION):
        return base.expanduser().resolve(strict=False)
    return (base / _default_bundle_name(project, phase, version, created_at)).expanduser().resolve(
        strict=False)


def list_bundle_paths(bundle_root: str | Path = DEFAULT_BUNDLE_ROOT) -> list[Path]:
    """Return portable bundles in the configured exchange directory."""
    root = Path(bundle_root).expanduser().resolve(strict=False)
    if not root.is_dir():
        return []
    return sorted(
        (path for path in root.iterdir()
         if path.is_file() and not path.is_symlink() and path.name.endswith(BUNDLE_EXTENSION)),
        key=lambda path: path.name.casefold(),
    )


def export_checkpoint(source_store: str | Path, phase: str, version: int, *,
                      output: str | Path | None = None, now: str | None = None,
                      code_revision: str | None = None,
                      owner: str | None = None) -> CheckpointExportReport:
    """Create one immutable, portable bundle from a validated checkpoint."""
    # Local import avoids a module cycle: importer uses bundle validation when
    # materializing an archive, while export reuses its checkpoint inspection.
    from living_evidence.tools.state.importer import inspect_checkpoint

    inspection = inspect_checkpoint(source_store, phase, version)
    if not inspection.compatible or inspection.source_checkpoint is None:
        messages = [item.message for item in inspection.issues if item.severity == "error"]
        raise CheckpointExportError("; ".join(messages) or "source checkpoint is not exportable")

    source_checkpoint = Path(inspection.source_checkpoint)
    forbidden = [item.path for item in inspection.manifest if _forbidden_payload_path(item.path)]
    if forbidden:
        issues = [BundleIssue(
            severity="error", code="sensitive_path_forbidden",
            message="Checkpoint contains a configuration or credential file excluded from bundles.",
            path=path,
        ) for path in forbidden]
        raise CheckpointExportError("checkpoint contains sensitive configuration paths", issues=issues)

    created_at = now or _now()
    export_id = uuid.uuid4().hex
    source_name = Path(inspection.source_store).name
    project_name = inspection.source_project_name or source_name
    target = _output_path(output, project=project_name, phase=phase,
                          version=version, created_at=created_at)
    source_root = Path(source_store).expanduser().resolve(strict=False)
    if target == source_root or _is_within(target, source_root):
        raise CheckpointExportError(
            f"bundle target must be outside the source store: {target}")
    if target.exists() or target.is_symlink():
        raise CheckpointExportError(f"bundle target already exists: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.partial-{export_id}")

    files = [BundleFile(path=item.path, size=item.size, sha256=item.sha256)
             for item in inspection.manifest]
    from living_evidence.tools.state.io import load_state
    snapshot_state = load_state(source_checkpoint)
    scope_summary = (snapshot_state.protocol.scope_string
                     if snapshot_state.protocol is not None else None)
    manifest = CheckpointBundleManifest(
        bundle_id=export_id,
        created_at=created_at,
        exporter_version=_package_version(),
        code_revision=code_revision,
        owner=_single_line(owner),
        scope_summary=_single_line(scope_summary),
        source_store_name=source_name,
        source_project_name=inspection.source_project_name,
        source_phase=phase,
        source_version=version,
        source_checkpoint_timestamp=inspection.source_checkpoint_timestamp,
        phase_state=inspection.phase_state,
        selected_phase_complete=inspection.selected_phase_complete,
        downstream_ready=inspection.downstream_ready,
        next_stage=inspection.next_stage,
        protocol_sha256=inspection.protocol_sha256,
        extraction_schema_versions=inspection.extraction_schema_versions,
        requires_reextract=inspection.requires_reextract,
        checkpoint_counts=inspection.checkpoint_counts,
        validation_issue_codes=[item.code for item in inspection.issues],
        contains_fulltext=any(PurePosixPath(item.path).parts[:1] == ("fulltext",)
                              for item in files),
        license_notice=(
            "The bundle may contain article full text. Share it only through storage approved "
            "for the source licenses and project access policy."
        ),
        file_count=len(files),
        total_bytes=sum(item.size for item in files),
        content_sha256=_content_sha(files),
        files=files,
    )
    instruction_bytes = _render_instruction(manifest, target.name)
    instruction_name = _instruction_name(target)
    manifest.instruction = BundleFile(
        path=instruction_name,
        size=len(instruction_bytes),
        sha256=hashlib.sha256(instruction_bytes).hexdigest(),
    )

    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED,
                             allowZip64=True) as archive:
            archive.writestr(BUNDLE_MANIFEST, manifest.model_dump_json(indent=2))
            archive.writestr(instruction_name, instruction_bytes)
            for item in sorted(files, key=lambda value: value.path):
                archive.write(source_checkpoint / Path(*PurePosixPath(item.path).parts),
                              arcname=f"{BUNDLE_PAYLOAD_PREFIX}{item.path}")
        validation = inspect_bundle(temporary)
        if not validation.compatible or validation.bundle_sha256 is None:
            raise CheckpointBundleError(validation)
        if target.exists() or target.is_symlink():
            raise CheckpointExportError(f"bundle target appeared during export: {target}")
        temporary.replace(target)
        validation.bundle_path = str(target)
        return CheckpointExportReport(
            export_id=export_id, exported=True, exported_at=created_at,
            source_store=str(Path(source_store).expanduser().resolve(strict=False)),
            source_checkpoint=str(source_checkpoint), bundle_path=str(target),
            bundle_sha256=validation.bundle_sha256, manifest=manifest,
            validation=validation,
        )
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def inspect_bundle(bundle_path: str | Path) -> CheckpointBundleInspection:
    """Validate archive structure, manifest, state, and every payload checksum."""
    input_path = Path(bundle_path).expanduser()
    input_is_symlink = input_path.is_symlink()
    bundle = input_path.resolve(strict=False)
    issues: list[BundleIssue] = []
    if input_is_symlink:
        _add_issue(issues, "error", "bundle_symlink", "Bundle must be a concrete file.", bundle)
    if not bundle.is_file():
        _add_issue(issues, "error", "bundle_missing", "Bundle file does not exist.", bundle)
        return CheckpointBundleInspection(bundle_path=str(bundle), compatible=False, issues=issues)

    try:
        bundle_sha = _hash_file(bundle)
    except OSError as exc:
        _add_issue(issues, "error", "bundle_unreadable", f"Bundle could not be read: {exc}", bundle)
        return CheckpointBundleInspection(bundle_path=str(bundle), compatible=False, issues=issues)

    manifest: CheckpointBundleManifest | None = None
    payload_state: ProjectState | None = None
    payload_schema_versions: set[int] = set()
    actual_files: list[BundleFile] = []
    try:
        with zipfile.ZipFile(bundle, "r") as archive:
            infos = archive.infolist()
            names = [item.filename for item in infos]
            non_payload_infos: list[zipfile.ZipInfo] = []
            if len(names) != len(set(names)) or len({name.casefold() for name in names}) != len(names):
                _add_issue(issues, "error", "duplicate_archive_path",
                           "Bundle contains duplicate or case-colliding archive paths.")
            for info in infos:
                if info.flag_bits & 0x1:
                    _add_issue(issues, "error", "encrypted_archive_entry",
                               "Encrypted bundle entries are unsupported.", info.filename)
                if info.is_dir():
                    continue
                if info.filename == BUNDLE_MANIFEST:
                    continue
                if not info.filename.startswith(BUNDLE_PAYLOAD_PREFIX):
                    non_payload_infos.append(info)
                    continue
                relative = info.filename[len(BUNDLE_PAYLOAD_PREFIX):]
                if not _safe_payload_path(relative):
                    _add_issue(issues, "error", "unsafe_payload_path",
                               "Bundle contains an unsafe payload path.", info.filename)
                if _forbidden_payload_path(relative):
                    _add_issue(issues, "error", "sensitive_path_forbidden",
                               "Bundle contains a configuration or credential path.", info.filename)
                if PurePosixPath(relative).parts[:1] == ("_checkpoints",):
                    _add_issue(issues, "error", "nested_checkpoint_catalog",
                               "Bundle payload cannot contain a checkpoint catalog.", info.filename)

            manifest_info = next((item for item in infos
                                  if item.filename == BUNDLE_MANIFEST and not item.is_dir()), None)
            if manifest_info is None:
                _add_issue(issues, "error", "manifest_missing",
                           "Bundle is missing manifest.json.", bundle)
            elif manifest_info.file_size > MAX_MANIFEST_BYTES:
                _add_issue(issues, "error", "manifest_too_large",
                           "Bundle manifest exceeds the supported size.", bundle)
            else:
                try:
                    manifest = CheckpointBundleManifest.model_validate_json(
                        archive.read(manifest_info))
                except (ValidationError, ValueError, OSError) as exc:
                    _add_issue(issues, "error", "manifest_invalid",
                               f"Bundle manifest is invalid: {exc}", bundle)

            if manifest is not None:
                instruction_name = manifest.instruction.path if manifest.instruction else None
                instruction_info = None
                if manifest.instruction is not None:
                    instruction_path = PurePosixPath(instruction_name)
                    if (not _safe_payload_path(instruction_name)
                            or len(instruction_path.parts) != 1
                            or not instruction_name.endswith("-instruction.md")):
                        _add_issue(issues, "error", "instruction_path_invalid",
                                   "The instruction file must be a safe root-level '*-instruction.md' path.",
                                   instruction_name)
                    instruction_info = next(
                        (item for item in non_payload_infos
                         if item.filename == instruction_name), None)
                    if instruction_info is None:
                        _add_issue(issues, "error", "instruction_missing",
                                   "The instruction file declared by the manifest is missing.",
                                   instruction_name)
                    elif instruction_info.file_size > MAX_INSTRUCTION_BYTES:
                        _add_issue(issues, "error", "instruction_too_large",
                                   "The embedded instruction exceeds the supported size.",
                                   instruction_name)
                    else:
                        instruction_bytes = archive.read(instruction_info)
                        if len(instruction_bytes) != manifest.instruction.size:
                            _add_issue(issues, "error", "instruction_size_mismatch",
                                       "Instruction size does not match the manifest.",
                                       instruction_name)
                        if hashlib.sha256(instruction_bytes).hexdigest() != \
                                manifest.instruction.sha256:
                            _add_issue(issues, "error", "instruction_checksum_mismatch",
                                       "Instruction checksum does not match the manifest.",
                                       instruction_name)
                        try:
                            instruction_bytes.decode("utf-8")
                        except UnicodeDecodeError:
                            _add_issue(issues, "error", "instruction_encoding_invalid",
                                       "The embedded instruction must be UTF-8 Markdown.",
                                       instruction_name)

                for info in non_payload_infos:
                    if info is instruction_info:
                        continue
                    _add_issue(issues, "error", "unexpected_archive_entry",
                               "Bundle contains an undeclared file outside manifest.json and payload/.",
                               info.filename)

                if manifest.bundle_format != BUNDLE_FORMAT:
                    _add_issue(issues, "error", "bundle_format_unsupported",
                               f"Unsupported bundle format: {manifest.bundle_format}")
                if manifest.bundle_format_version != BUNDLE_FORMAT_VERSION:
                    _add_issue(issues, "error", "bundle_version_unsupported",
                               f"Unsupported bundle format version: {manifest.bundle_format_version}")
                if manifest.exporter_extraction_schema_version > SCHEMA_VERSION:
                    _add_issue(issues, "error", "exporter_schema_too_new",
                               "Bundle was created by a newer extraction schema version.")
                if manifest.total_bytes > MAX_BUNDLE_UNCOMPRESSED_BYTES:
                    _add_issue(issues, "error", "bundle_payload_too_large",
                               "Bundle payload exceeds the supported uncompressed size.")

                expected = {f"{BUNDLE_PAYLOAD_PREFIX}{item.path}": item
                            for item in manifest.files}
                if len(expected) != len(manifest.files):
                    _add_issue(issues, "error", "manifest_duplicate_path",
                               "Bundle manifest contains duplicate file paths.")
                actual_infos = {item.filename: item for item in infos
                                if not item.is_dir() and
                                item.filename.startswith(BUNDLE_PAYLOAD_PREFIX)}
                for name in sorted(set(expected) - set(actual_infos)):
                    _add_issue(issues, "error", "payload_file_missing",
                               "A file listed in the manifest is missing from payload/.", name)
                for name in sorted(set(actual_infos) - set(expected)):
                    _add_issue(issues, "error", "payload_file_unlisted",
                               "Payload contains a file absent from the manifest.", name)

                for name in sorted(set(expected) & set(actual_infos)):
                    expected_file = expected[name]
                    info = actual_infos[name]
                    digest = hashlib.sha256()
                    size = 0
                    with archive.open(info, "r") as handle:
                        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                            size += len(chunk)
                            digest.update(chunk)
                    actual = BundleFile(
                        path=expected_file.path, size=size, sha256=digest.hexdigest())
                    actual_files.append(actual)
                    if size != expected_file.size:
                        _add_issue(issues, "error", "payload_size_mismatch",
                                   "Payload file size does not match the manifest.", name)
                    if actual.sha256 != expected_file.sha256:
                        _add_issue(issues, "error", "payload_checksum_mismatch",
                                   "Payload checksum does not match the manifest.", name)

                state_name = f"{BUNDLE_PAYLOAD_PREFIX}state.json"
                if state_name in actual_infos:
                    try:
                        payload_state = ProjectState.model_validate_json(
                            archive.read(actual_infos[state_name]))
                    except (ValidationError, ValueError, OSError) as exc:
                        _add_issue(issues, "error", "payload_state_invalid",
                                   f"Payload state.json is invalid: {exc}", state_name)
                else:
                    _add_issue(issues, "error", "payload_state_missing",
                               "Bundle payload is missing state.json.", state_name)

                for name, info in sorted(actual_infos.items()):
                    if not name.startswith(f"{BUNDLE_PAYLOAD_PREFIX}studies/") \
                            or not name.endswith(".json"):
                        continue
                    try:
                        study = json.loads(archive.read(info))
                    except (json.JSONDecodeError, OSError, UnicodeDecodeError) as exc:
                        _add_issue(issues, "error", "payload_study_invalid",
                                   f"Payload study JSON is invalid: {exc}", name)
                        continue
                    value = study.get("extracted_schema_version") if isinstance(study, dict) else None
                    if value is not None:
                        try:
                            payload_schema_versions.add(int(value))
                        except (TypeError, ValueError):
                            _add_issue(issues, "error", "payload_study_schema_invalid",
                                       "Payload study schema version is not an integer.", name)
            else:
                for info in non_payload_infos:
                    _add_issue(issues, "error", "unexpected_archive_entry",
                               "Bundle contains a file outside manifest.json and payload/.",
                               info.filename)
    except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
        _add_issue(issues, "error", "bundle_archive_invalid",
                   f"Bundle archive could not be read: {exc}", bundle)

    actual_total = sum(item.size for item in actual_files)
    actual_content_sha = _content_sha(actual_files) if actual_files else None
    if manifest is not None:
        if len(actual_files) != manifest.file_count:
            _add_issue(issues, "error", "payload_file_count_mismatch",
                       "Payload file count does not match the manifest.")
        if actual_total != manifest.total_bytes:
            _add_issue(issues, "error", "payload_total_bytes_mismatch",
                       "Payload total size does not match the manifest.")
        if actual_content_sha != manifest.content_sha256:
            _add_issue(issues, "error", "payload_content_checksum_mismatch",
                       "Aggregate payload checksum does not match the manifest.")
        if sorted(payload_schema_versions) != sorted(manifest.extraction_schema_versions):
            _add_issue(issues, "error", "payload_schema_versions_mismatch",
                       "Payload extraction schema versions do not match the manifest.")

    if manifest is not None and payload_state is not None:
        if manifest.source_project_name != payload_state.project_name:
            _add_issue(issues, "error", "payload_project_name_mismatch",
                       "Payload project name does not match the manifest.")
        if manifest.protocol_sha256 != _protocol_sha256(payload_state):
            _add_issue(issues, "error", "payload_protocol_mismatch",
                       "Payload protocol does not match the manifest fingerprint.")
        state_phase = _PHASE_TO_STATE.get(manifest.source_phase, "unsupported")
        if state_phase == "unsupported":
            _add_issue(issues, "error", "bundle_phase_unsupported",
                       f"Bundle checkpoint phase is unsupported: {manifest.source_phase}")
        elif state_phase is None:
            actual_phase_state = "done" if payload_state.protocol is not None else "blocked"
            actual_complete = payload_state.protocol is not None
            if manifest.phase_state != actual_phase_state:
                _add_issue(issues, "error", "payload_phase_state_mismatch",
                           "Payload protocol state does not match the manifest.")
            if manifest.selected_phase_complete != actual_complete:
                _add_issue(issues, "error", "payload_phase_completeness_mismatch",
                           "Payload protocol completeness does not match the manifest.")
        else:
            ledger_phase = payload_state.phases.get(state_phase)
            actual_phase_state = ledger_phase.status.value if ledger_phase is not None else None
            actual_complete = actual_phase_state == "done"
            if manifest.phase_state != actual_phase_state:
                _add_issue(issues, "error", "payload_phase_state_mismatch",
                           "Payload phase state does not match the manifest.")
            if manifest.selected_phase_complete != actual_complete:
                _add_issue(issues, "error", "payload_phase_completeness_mismatch",
                           "Payload phase completeness does not match the manifest.")

    return CheckpointBundleInspection(
        bundle_path=str(bundle), bundle_sha256=bundle_sha,
        compatible=not any(item.severity == "error" for item in issues),
        manifest=manifest, actual_file_count=len(actual_files),
        actual_total_bytes=actual_total, actual_content_sha256=actual_content_sha,
        issues=issues,
    )


def extract_bundle_payload(bundle_path: str | Path, destination: str | Path,
                           *, inspection: CheckpointBundleInspection | None = None) -> Path:
    """Safely materialize a validated payload into a new directory."""
    validation = inspection or inspect_bundle(bundle_path)
    if not validation.compatible or validation.manifest is None:
        raise CheckpointBundleError(validation)
    destination_path = Path(destination).expanduser().resolve(strict=False)
    if destination_path.exists() or destination_path.is_symlink():
        raise FileExistsError(f"bundle extraction target already exists: {destination_path}")
    destination_path.mkdir(parents=True, exist_ok=False)
    expected = {item.path: item for item in validation.manifest.files}
    try:
        with zipfile.ZipFile(validation.bundle_path, "r") as archive:
            for relative, item in sorted(expected.items()):
                if not _safe_payload_path(relative):
                    raise CheckpointBundleError(validation)
                target = destination_path.joinpath(*PurePosixPath(relative).parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                digest = hashlib.sha256()
                size = 0
                with archive.open(f"{BUNDLE_PAYLOAD_PREFIX}{relative}", "r") as source, \
                        target.open("wb") as output:
                    for chunk in iter(lambda: source.read(1024 * 1024), b""):
                        size += len(chunk)
                        digest.update(chunk)
                        output.write(chunk)
                if size != item.size or digest.hexdigest() != item.sha256:
                    raise CheckpointExportError(
                        f"payload changed during extraction: {relative}")
        return destination_path
    except BaseException:
        shutil.rmtree(destination_path, ignore_errors=True)
        raise
