"""Backups of a project, and the package that shares it with someone else.

A backup is a full copy of the project inside its own folder, under
`_checkpoints/<stage>/v<n>/`. The command line and earlier versions of the app use
the same folders, so everything they saved is listed here too. A shared package is
one `.lecp.zip` file that opens as a new project on another computer.

The stage folder and version are a backup's key ("extract.3"). People see its name.
"""
from __future__ import annotations

import re
import shutil
import unicodedata
import uuid
import zipfile
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from living_evidence.tools.state.bundle import (
    BUNDLE_EXTENSION, BUNDLE_MANIFEST, CheckpointBundleManifest, _hash_file, export_checkpoint,
    list_bundle_paths,
)
from living_evidence.tools.state.checkpoint import (
    CHECKPOINTS_DIR, checkpoint_dir, next_safe_version, reconcile_checkpoint_catalog,
    restore_checkpoint, snapshot_store,
)
from living_evidence.tools.state.io import load_state, save_state, state_path
from living_evidence.tools.state.ledger import next_checkpoint_version, record_checkpoint
from living_evidence.tools.step_names import saved_after

BACKUP = "backup"
SAFETY_REASON = "pre-restore-safety-net"
_OLD_FULL_COPY = "full-store-freeze"                    # what the older page called a backup
_OLD_DEFAULT_REASONS = {"team-testing-handoff", "manual-full-store-freeze"}
_REASON_NAMES = {
    "checkpoint-bundle-import": "As imported",
    "historical-checkpoint-import": "As imported",
    "before-protocol-change": "Before the protocol changed",
    SAFETY_REASON: "Before restoring a backup",
}
_KEY = re.compile(r"^([A-Za-z0-9_-]+)\.([1-9][0-9]*)$")


class SavedError(RuntimeError):
    """Something a person can act on; shown as it is."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def date_label(when: datetime) -> str:
    local = when.astimezone()
    return f"{local:%b} {local.day}, {local.year}"


def default_name(project: str, when: datetime | None = None) -> str:
    return f"{project} · {date_label(when or _utc_now())}"


def project_name(store: str | Path) -> str:
    return load_state(store).project_name or Path(store).resolve().name


def parse_key(key: str) -> tuple[str, int]:
    match = _KEY.match(key or "")
    if match is None:
        raise SavedError("There is no such backup.")
    return match.group(1), int(match.group(2))


def size_label(count: int) -> str:
    """A size the way Finder counts it."""
    for unit, divisor, digits in (("GB", 1e9, 1), ("MB", 1e6, 0)):
        if count >= divisor:
            return f"{count / divisor:.{digits}f} {unit}"
    return f"{round(count / 1e3)} KB"


def _tree(path: Path) -> tuple[int, int]:
    import os
    files = total = 0
    folders = [str(path)]
    while folders:
        with os.scandir(folders.pop()) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    folders.append(entry.path)
                else:
                    files += 1
                    total += entry.stat(follow_symlinks=False).st_size
    return files, total


@lru_cache(maxsize=512)
def _backup_facts(path: str, changed: int) -> dict[str, int]:
    """Counted once: a backup never changes."""
    from living_evidence.tools.claims.curation import active_claim_paths
    files, size = _tree(Path(path))
    return {"files": files, "bytes": size, "findings": len(active_claim_paths(path)),
            "studies": len(list((Path(path) / "studies").glob("s_*.json")))}


def _name_and_note(checkpoint) -> tuple[str, str | None, bool]:
    config = checkpoint.config
    reason = str(config.get("reason") or "")
    note = str(config["note"]) if config.get("note") else None
    automatic = config.get("kind") not in (BACKUP, _OLD_FULL_COPY)
    if config.get("name"):
        return str(config["name"]), note, automatic
    if config.get("kind") == _OLD_FULL_COPY:
        if not note and reason and reason not in _OLD_DEFAULT_REASONS:
            note = reason
        return "Full backup", note, automatic
    return _REASON_NAMES.get(reason) or saved_after(checkpoint.phase), note, automatic


def list_backups(store: str | Path) -> list[dict[str, Any]]:
    """Every backup of this project, newest first."""
    store = Path(store)
    state = load_state(store)
    reconcile_checkpoint_catalog(store, state)
    rows = []
    for checkpoint in state.checkpoints:
        path = checkpoint_dir(store, checkpoint.phase, checkpoint.version)
        if not path.is_dir():
            continue
        name, note, automatic = _name_and_note(checkpoint)
        rows.append({"kind": "backup", "key": f"{checkpoint.phase}.{checkpoint.version}", "name": name,
                     "note": note, "automatic": automatic, "saved_at": checkpoint.timestamp,
                     **_backup_facts(str(path.resolve()), path.stat().st_mtime_ns)})
    return sorted(rows, key=lambda row: row["saved_at"], reverse=True)


@lru_cache(maxsize=512)
def _package_facts(path: str, changed: int, size: int) -> dict[str, Any]:
    name = Path(path).name
    try:
        with zipfile.ZipFile(path) as archive:
            manifest = CheckpointBundleManifest.model_validate_json(archive.read(BUNDLE_MANIFEST))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        return {"name": name, "unreadable": True, "bytes": size,
                "saved_at": datetime.fromtimestamp(changed / 1e9, timezone.utc).isoformat()}
    held = {item.path for item in manifest.files}
    return {"name": manifest.title or manifest.source_project_name or name, "unreadable": False,
            "project": manifest.source_project_name or manifest.source_store_name,
            "store": manifest.source_store_name, "saved_at": manifest.created_at, "bytes": size,
            "files": manifest.file_count, "unpacked": manifest.total_bytes,
            "findings": sum(p.startswith("claims/c_") for p in held),
            "studies": sum(p.startswith("studies/s_") for p in held),
            "has_dashboard": "synthesis/synthesis.json" in held and "dashboard.html" in held,
            "sha256": _hash_file(Path(path))}


def package_facts(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    stat = path.stat()
    return {"kind": "package", "file": path.name, "path": str(path),
            **_package_facts(str(path), stat.st_mtime_ns, stat.st_size)}


def list_packages(root: str | Path) -> list[dict[str, Any]]:
    """Every package in the folder, whichever project it came from, newest first."""
    return sorted((package_facts(path) for path in list_bundle_paths(root)),
                  key=lambda row: row["saved_at"], reverse=True)


def _require_room(folder: Path, needed: int) -> None:
    free = shutil.disk_usage(folder).free
    if free < needed * 1.1:
        raise SavedError(f"Not enough free space: this needs about {size_label(int(needed * 1.1))}, and "
                         f"{size_label(free)} is free. Delete something from the list, or free up space.")


def _live_size(store: Path) -> int:
    return sum(_tree(entry)[1] if entry.is_dir() else entry.stat().st_size
               for entry in store.iterdir() if entry.name != CHECKPOINTS_DIR)


def _stage(store: Path, state) -> str:
    """The folder a backup goes in: how far the project's own files show it got."""
    if (store / "synthesis" / "synthesis.json").is_file():
        return "dashboard"
    fidelity = state.phases.get("fidelity")
    if fidelity is not None and fidelity.status.value == "done":
        return "fidelity"
    if any((store / "claims").glob("c_*.json")):
        return "extract"
    return "find" if any((store / "studies").glob("s_*.json")) else "protocol"


def _clean(text: str | None, limit: int) -> str | None:
    return " ".join((text or "").split())[:limit] or None


def save_backup(store: str | Path, *, name: str | None = None, note: str | None = None,
                automatic: dict[str, Any] | None = None, stage: str | None = None) -> dict[str, Any]:
    """Copy the whole project into a new backup. `automatic` marks one the app takes itself."""
    store = Path(store)
    _require_room(store, _live_size(store))
    now = _utc_now()
    state = load_state(store)
    name = _clean(name, 120) or default_name(state.project_name or store.resolve().name, now)
    stage = stage or _stage(store, state)
    version = next_safe_version(store, stage, next_checkpoint_version(state, stage))
    snapshot_store(store, stage, version)
    counts = dict(state.phases[stage].counts) if stage in state.phases else {}
    record_checkpoint(state, stage, config={**(automatic or {"kind": BACKUP}), "name": name,
                                            **({"note": note} if (note := _clean(note, 300)) else {})},
                      counts=counts, now=now.isoformat(), version=version)
    save_state(state, store)
    return {"key": f"{stage}.{version}", "name": name}


def _find(store: Path, key: str):
    """The project's state with every backup on its list, and the one named by `key`."""
    phase, version = parse_key(key)
    state = load_state(store)
    reconcile_checkpoint_catalog(store, state)
    found = next((c for c in state.checkpoints if (c.phase, c.version) == (phase, version)), None)
    if found is None or not checkpoint_dir(store, phase, version).is_dir():
        raise SavedError("There is no such backup.")
    return state, found


def describe_backup(store: str | Path, key: str, *, name: str | None = None,
                    note: str | None = None) -> dict[str, Any]:
    """Change a backup's name or note. The backup itself is not touched."""
    store = Path(store)
    state, found = _find(store, key)
    for field, text in (("name", _clean(name, 120)), ("note", _clean(note, 300))):
        if text:
            found.config[field] = text
    save_state(state, store)
    shown, noted, _ = _name_and_note(found)
    return {"key": key, "name": shown, "note": noted}


def restore_backup(store: str | Path, key: str) -> dict[str, Any]:
    """Put the project back as a backup has it, after backing up what is there now."""
    store = Path(store)
    _, found = _find(store, key)
    name = _name_and_note(found)[0]
    snapshot = checkpoint_dir(store, found.phase, found.version)
    _require_room(store, _live_size(store) + _tree(snapshot)[1])
    undoing = found.config.get("reason") == SAFETY_REASON
    safety = save_backup(store, stage=found.phase,
                         name="Before undoing a restore" if undoing else f"Before restoring “{name}”",
                         automatic={"reason": SAFETY_REASON, "restoring_to": found.version})
    restore_checkpoint(store, found.phase, found.version)
    return {"name": name, "safety": safety["name"]}


def delete_backup(store: str | Path, key: str) -> str:
    """Remove one backup for good; returns the name it had."""
    store = Path(store)
    state, found = _find(store, key)
    path = checkpoint_dir(store, found.phase, found.version)
    going = path.with_name(f".deleting-{uuid.uuid4().hex}")
    path.rename(going)                       # off the list at once, even if removing it is cut short
    state.checkpoints = [c for c in state.checkpoints if c is not found]
    if state.active_checkpoints.get(found.phase) == found.version:
        state.active_checkpoints[found.phase] = 0
    save_state(state, store)
    shutil.rmtree(going, ignore_errors=True)
    if not any(path.parent.iterdir()):
        path.parent.rmdir()
    return _name_and_note(found)[0]


def package_filename(name: str, when: datetime | None = None) -> str:
    """"GLP-1 · Dec 7, 2026" becomes glp-1-2026-12-07.lecp.zip: plain letters, for any computer."""
    when = when or _utc_now()
    day = f"{when.astimezone():%Y-%m-%d}"

    def plain(text: str) -> str:
        text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
        return re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-._")[:80]
    label = f" · {date_label(when)}"
    if name.endswith(label):
        base = f"{plain(name[:-len(label)]) or 'project'}-{day}"
    else:
        base = plain(name) or f"project-{day}"
    return base + BUNDLE_EXTENSION


def free_path(folder: Path, filename: str) -> Path:
    """`filename` in `folder`, with a number added when that name is taken."""
    base = filename[:-len(BUNDLE_EXTENSION)]
    path, number = folder / filename, 2
    while path.exists() or path.is_symlink():
        path, number = folder / f"{base}-{number}{BUNDLE_EXTENSION}", number + 1
    return path


def share_problem(store: str | Path) -> str | None:
    """Why the project cannot be shared yet, or None."""
    store = Path(store)
    if load_state(store).protocol is None:
        return "Save a protocol first: this project has none."
    if not (store / "synthesis" / "synthesis.json").is_file():
        return "Run Group by question first, so there are results to share."
    return None


def dashboard_outdated(store: str | Path) -> bool:
    """True when the dashboard does not show the project's present findings."""
    from living_evidence.tools.state.step_status import synthesis_current
    synthesis, page = Path(store) / "synthesis" / "synthesis.json", Path(store) / "dashboard.html"
    return synthesis.is_file() and (
        not synthesis_current(Path(store)) or not page.is_file()
        or page.stat().st_mtime < synthesis.stat().st_mtime)


def share_project(store: str | Path, folder: str | Path, *, name: str | None = None,
                  on_progress: Callable[[dict], None] | None = None) -> dict[str, Any]:
    """Make one file that opens elsewhere as a new project, dashboard and results included.

    The copy the file is made from is temporary, so sharing leaves the project as it was
    and takes no lasting space besides the file."""
    store, folder = Path(store), Path(folder)
    if problem := share_problem(store):
        raise SavedError(problem)
    tell = on_progress or (lambda event: None)
    if not (store / "dashboard.html").is_file():
        from living_evidence.tools.dashboard.build import build_dashboard
        build_dashboard(store)
    now = _utc_now()
    name = _clean(name, 120) or default_name(project_name(store), now)
    _require_room(store, int(_live_size(store) * 1.3))
    holding = store / CHECKPOINTS_DIR
    had_holding = holding.exists()
    # Only one run at a time per project, so a folder left here is from one that was cut short.
    for left in holding.glob(".sharing-*"):
        shutil.rmtree(left, ignore_errors=True)
    work = holding / f".sharing-{uuid.uuid4().hex}"
    source = work / store.resolve().name                  # the package records this folder's name
    try:
        tell({"phase": "share", "i": 0, "n": 2, "detail": "Copying the project"})
        snapshot = snapshot_store(store, "dashboard", 1, into=source)
        state = load_state(snapshot)
        state.checkpoints, state.active_checkpoints = [], {}
        record_checkpoint(state, "dashboard", config={"name": name},
                          counts=_result_counts(store), now=now.isoformat(), version=1)
        save_state(state, snapshot)
        tell({"phase": "share", "i": 1, "n": 2, "detail": "Packing and checking the file"})
        folder.mkdir(parents=True, exist_ok=True)
        report = export_checkpoint(source, "dashboard", 1, title=name, now=now.isoformat(),
                                   output=free_path(folder, package_filename(name, now)))
    finally:
        shutil.rmtree(work, ignore_errors=True)
        if not had_holding and holding.is_dir() and not any(holding.iterdir()):
            holding.rmdir()
    path = Path(report.bundle_path)
    return {"name": name, "file": path.name, "path": str(path), "bytes": path.stat().st_size,
            "sha256": report.bundle_sha256}


def _result_counts(store: Path) -> dict[str, Any]:
    import json
    counts = json.loads((store / "synthesis" / "synthesis.json").read_text(encoding="utf-8")).get("counts") or {}
    return {key: counts.get(key) for key in ("findings", "studies", "questions", "multi_study_questions",
                                             "questions_with_two_ratios")}


def package_backup(store: str | Path, key: str, folder: str | Path) -> Path:
    """One backup as a file, to keep elsewhere. It opens as a shared project does."""
    store = Path(store)
    _, found = _find(store, key)
    name = _name_and_note(found)[0]
    report = export_checkpoint(store, found.phase, found.version, title=name,
                               output=free_path(Path(folder), package_filename(name)))
    return Path(report.bundle_path)


_NEWER = {"bundle_version_unsupported", "exporter_schema_too_new", "extraction_schema_too_new"}
_NOT_ALLOWED = {"bundle_symlink", "encrypted_archive_entry", "unsafe_payload_path",
                "sensitive_path_forbidden", "nested_checkpoint_catalog", "unexpected_archive_entry",
                "payload_file_unlisted", "bundle_payload_too_large"}


def why_not_opened(issues) -> str:
    """One sentence for a package that did not pass its checks."""
    codes = {issue.code for issue in issues if issue.severity == "error"}
    if "target_store_exists" in codes:
        return "A project with this name already exists. Choose another name."
    if codes & _NEWER:
        return "This package was made by a newer version of this app. Update the app, then try again."
    if codes & _NOT_ALLOWED:
        return "This package holds something a shared project may not hold, so it was not opened."
    return ("This file is damaged or incomplete, or is not a shared package. Ask for it again, and compare "
            "its SHA-256 with the sender's.")
