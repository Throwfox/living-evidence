"""Web entry points for portable checkpoint export and import."""
from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse

from living_evidence.tools.state.bundle import (
    CheckpointBundleError,
    CheckpointExportError,
    export_checkpoint,
    list_bundle_paths,
)
from living_evidence.tools.state.importer import (
    CheckpointImportError,
    import_checkpoint_bundle,
    inspect_checkpoint,
    inspect_checkpoint_bundle,
)
from living_evidence.tools.state.io import load_state, state_path
from living_evidence.tools.state.checkpoint import reconcile_checkpoint_catalog
from living_evidence.webapp.routes.home import _projects, _slug_base, stores_root

router = APIRouter()


def _bundle_root(request: Request) -> Path:
    root = request.app.state.bundles_root.expanduser().resolve(strict=False)
    root.mkdir(parents=True, exist_ok=True)
    return root


def _bundle_path(request: Request, bundle_name: str) -> Path:
    root = _bundle_root(request)
    if not bundle_name or Path(bundle_name).name != bundle_name:
        raise HTTPException(400, "select a bundle from the configured exchange directory")
    candidate = root / bundle_name
    if candidate.is_symlink():
        raise HTTPException(404, "checkpoint bundle was not found")
    path = candidate.resolve(strict=False)
    if path.parent != root or not path.is_file():
        raise HTTPException(404, "checkpoint bundle was not found")
    return path


def _project_target(request: Request, project_name: str) -> tuple[str, Path, str | None]:
    name = project_name.strip()
    if not name:
        return "", Path(), "Project name is required."
    root = stores_root(request).resolve()
    slug = _slug_base(name)
    target = root / slug
    conflicts = [
        project for project in _projects(root)
        if _slug_base(project["name"]) == slug or _slug_base(project["slug"]) == slug
    ]
    if conflicts or target.exists() or target.is_symlink():
        return slug, target, "A project with this name or address already exists."
    return slug, target, None


def _import_context(request: Request, **extra) -> dict:
    bundles = list_bundle_paths(_bundle_root(request))
    context = {
        "bundles": bundles,
        "bundle_count": len(bundles),
        "selected_bundle": "",
        "project_name": "",
        "inspection": None,
        "import_error": None,
    }
    context.update(extra)
    return context


def _render_import(request: Request, *, status_code: int = 200, **context):
    return request.app.state.templates.TemplateResponse(
        request, "checkpoint_import.html", _import_context(request, **context),
        status_code=status_code,
    )


@router.get("/checkpoint-bundles/import")
def import_page(request: Request):
    return _render_import(request)


@router.get("/checkpoint-bundles/{bundle_name}/download")
def download_bundle(request: Request, bundle_name: str):
    bundle = _bundle_path(request, bundle_name)
    return FileResponse(
        path=bundle,
        filename=bundle.name,
        media_type="application/zip",
    )


@router.post("/checkpoint-bundles/import/inspect")
def import_inspect(request: Request, bundle_name: str = Form(...),
                   project_name: str = Form(...)):
    slug, target, error = _project_target(request, project_name)
    if error:
        return _render_import(
            request, status_code=409, selected_bundle=bundle_name,
            project_name=project_name, import_error=error,
        )
    bundle = _bundle_path(request, bundle_name)
    inspection = inspect_checkpoint_bundle(bundle, target)
    return _render_import(
        request, selected_bundle=bundle_name, project_name=project_name.strip(),
        target_slug=slug, inspection=inspection,
    )


@router.post("/checkpoint-bundles/import")
def import_bundle(request: Request, bundle_name: str = Form(...),
                  project_name: str = Form(...),
                  expected_bundle_sha256: str = Form(...)):
    slug, target, error = _project_target(request, project_name)
    if error:
        return _render_import(
            request, status_code=409, selected_bundle=bundle_name,
            project_name=project_name, import_error=error,
        )
    bundle = _bundle_path(request, bundle_name)
    inspection = inspect_checkpoint_bundle(bundle, target)
    if inspection.bundle_sha256 != expected_bundle_sha256:
        return _render_import(
            request, status_code=409, selected_bundle=bundle_name,
            project_name=project_name, target_slug=slug, inspection=inspection,
            import_error="The bundle changed after preview. Inspect it again before importing.",
        )
    try:
        import_checkpoint_bundle(bundle, target, project_name=project_name.strip())
    except (CheckpointImportError, CheckpointBundleError, FileExistsError,
            FileNotFoundError, OSError, ValueError) as exc:
        return _render_import(
            request, status_code=409, selected_bundle=bundle_name,
            project_name=project_name, target_slug=slug, inspection=inspection,
            import_error=str(exc),
        )
    return RedirectResponse(
        f"/store/{quote(slug)}?checkpoint_imported=true", status_code=303)


def _export_context(request: Request, slug: str, **extra) -> dict:
    store = request.app.state.stores_root / slug
    if not state_path(store).exists():
        raise HTTPException(404, f"no store named {slug!r}")
    state = load_state(store)
    reconcile_checkpoint_catalog(store, state)
    checkpoints = sorted(state.checkpoints, key=lambda item: (item.phase, -item.version))
    selected = None
    if checkpoints:
        active = [item for item in checkpoints
                  if state.active_checkpoints.get(item.phase) == item.version]
        selected = active[0] if active else checkpoints[0]
    context = {
        "slug": slug,
        "project_name": state.project_name,
        "active": "checkpoints",
        "checkpoints": checkpoints,
        "selected_phase": selected.phase if selected else "",
        "selected_version": selected.version if selected else "",
        "owner": "",
        "inspection": None,
        "export_report": None,
        "export_error": None,
    }
    context.update(extra)
    return context


def _render_export(request: Request, slug: str, *, status_code: int = 200, **context):
    return request.app.state.templates.TemplateResponse(
        request, "checkpoint_export.html", _export_context(request, slug, **context),
        status_code=status_code,
    )


def _checkpoint_selection(value: str) -> tuple[str, int]:
    phase, separator, raw_version = value.partition(":")
    if not separator or not phase or not raw_version.isdigit() or int(raw_version) < 1:
        raise HTTPException(400, "select a valid checkpoint")
    return phase, int(raw_version)


@router.get("/store/{slug}/checkpoints/export")
def export_page(request: Request, slug: str):
    return _render_export(request, slug)


@router.post("/store/{slug}/checkpoints/export/inspect")
def export_inspect(request: Request, slug: str, checkpoint: str = Form(...),
                   owner: str = Form("")):
    phase, version = _checkpoint_selection(checkpoint)
    store = request.app.state.stores_root / slug
    inspection = inspect_checkpoint(store, phase, version)
    return _render_export(
        request, slug, selected_phase=phase, selected_version=version,
        inspection=inspection, owner=owner.strip(),
    )


@router.post("/store/{slug}/checkpoints/export")
def export_bundle(request: Request, slug: str, checkpoint: str = Form(...),
                  expected_content_sha256: str = Form(...), owner: str = Form("")):
    phase, version = _checkpoint_selection(checkpoint)
    store = request.app.state.stores_root / slug
    inspection = inspect_checkpoint(store, phase, version)
    if inspection.content_sha256 != expected_content_sha256:
        return _render_export(
            request, slug, status_code=409, selected_phase=phase,
            selected_version=version, inspection=inspection, owner=owner.strip(),
            export_error="The checkpoint changed after preview. Inspect it again before exporting.",
        )
    try:
        report = export_checkpoint(
            store, phase, version, output=_bundle_root(request), owner=owner)
    except (CheckpointExportError, CheckpointBundleError, FileExistsError,
            FileNotFoundError, OSError, ValueError) as exc:
        return _render_export(
            request, slug, status_code=409, selected_phase=phase,
            selected_version=version, inspection=inspection, owner=owner.strip(),
            export_error=str(exc),
        )
    return _render_export(
        request, slug, selected_phase=phase, selected_version=version,
        inspection=inspection, owner=owner.strip(), export_report=report,
        export_bundle_name=Path(report.bundle_path).name,
    )
