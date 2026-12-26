"""Setup: is this computer ready to run the pipeline? Each check is ok or has a
one-line fix. The OpenRouter key is only ever reported as set or not set."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from living_evidence.tools.config import config_warnings, strip_placeholders
from living_evidence.webapp.jobs import JobBusy

router = APIRouter()
SETUP_SLUG = "_setup"          # the index build runs as a job under this name


def _config(request: Request) -> dict:
    path = request.app.state.config_path
    if path.exists():
        try:
            return strip_placeholders(json.loads(path.read_text(encoding="utf-8")))
        except ValueError:
            return {}
    return {}


def _check_settings(config_path: Path) -> dict:
    warnings = config_warnings(config_path)
    if not warnings:
        return {"name": "Settings file", "ok": True, "text": "Every setting in it is one the app reads."}
    return {"name": "Settings file", "ok": False, "text": "; ".join(warnings) + ".",
            "fix": f"Correct or remove these in {config_path.name}."}


def _check_key(cfg: dict) -> dict:
    if cfg.get("openrouter_api_key"):
        return {"name": "OpenRouter key", "ok": True, "text": "The key is set."}
    return {"name": "OpenRouter key", "ok": False, "text": "The key is not set.",
            "fix": "Add openrouter_api_key to config.json (a key from openrouter.ai/keys)."}


def _check_gate(cfg: dict, config_path: Path) -> dict:
    from living_evidence.tools.digest import gate
    try:
        gate.preflight_gate(gate.resolve_gate(cfg, config_path))
    except gate.GateUnreachable as exc:
        return {"name": "Citation gate", "ok": False, "text": f"It cannot start: {exc}",
                "fix": "Run ./scripts/install.sh again; it builds the gate's own environment."}
    except Exception as exc:     # anything else that stops it
        return {"name": "Citation gate", "ok": False, "text": f"{type(exc).__name__}: {exc}",
                "fix": "Run ./scripts/install.sh again; it builds the gate's own environment."}
    return {"name": "Citation gate", "ok": True, "text": "It starts and answers a test lookup."}


def _check_index(cfg: dict, config_path: Path) -> dict:
    from living_evidence.tools.synthesis.athena import REQUIRED_FILES, AthenaIndex, vocabulary_paths
    athena_dir, index_path = vocabulary_paths(cfg, config_path)
    check = {"name": "Vocabulary index (Athena)", "ok": False, "can_build": False,
             "athena_dir": str(athena_dir), "index_path": str(index_path)}
    if index_path.is_file():
        try:
            release = AthenaIndex(index_path).release()
        except Exception as exc:
            check.update(text=f"The index at {index_path} cannot be read: {exc}",
                         fix="Build it again.", can_build=athena_dir.is_dir())
            return check
        check.update(ok=True, text=f"Built: {release}.")
        return check
    if all((athena_dir / name).is_file() for name in REQUIRED_FILES):
        check.update(text=f"The download is in {athena_dir} but the index is not built yet.",
                     fix="Build it (about a minute).", can_build=True)
    else:
        check.update(text=f"No Athena download in {athena_dir}.",
                     fix="Download the Athena vocabularies (SNOMED, RxNorm, RxNorm Extension, "
                         "ATC) into that folder: see the README.")
    return check


def _check_profile(cfg: dict) -> dict:
    from living_evidence.tools.synthesis.profile import load_profile
    name = (cfg.get("synthesis") or {}).get("profile") or "diabetes-drugs-cancer"
    try:
        profile = load_profile(name)
    except (OSError, ValueError) as exc:
        return {"name": "Default profile", "ok": False, "text": f"{name} cannot be read: {exc}",
                "fix": "Fix synthesis.profile in config.json, or remove it to use the shipped one."}
    return {"name": "Default profile", "ok": True,
            "text": f"{profile.title or profile.name} ({name}). A project can choose its own."}


@router.get("/setup")
def setup_page(request: Request):
    cfg = _config(request)
    config_path = request.app.state.config_path
    job = request.app.state.jobs.get(SETUP_SLUG)
    build = None
    if job is not None:
        build = {"running": not job.done, "error": job.error,
                 "text": ("Building the vocabulary index…" if not job.done
                          else (f"The index could not be built: {job.error}" if job.error
                                else "The vocabulary index was built."))}
    checks = [_check_key(cfg), _check_settings(config_path), _check_gate(cfg, config_path), _check_index(cfg, config_path),
              _check_profile(cfg)]
    return request.app.state.templates.TemplateResponse(request, "setup.html", {
        "checks": checks, "build": build, "config_path": str(config_path),
        "config_exists": config_path.exists(), "active": "setup"})


@router.post("/setup/athena/build")
def build_index_now(request: Request):
    from living_evidence.tools.synthesis import athena
    cfg = _config(request)
    athena_dir, index_path = athena.vocabulary_paths(cfg, request.app.state.config_path)
    index_path.parent.mkdir(parents=True, exist_ok=True)

    def run(control):
        def say(message):
            control.on_progress({"phase": "vocab-index", "detail": str(message)})
        return athena.build_index(athena_dir, index_path, on_progress=say)

    try:
        request.app.state.jobs.start(SETUP_SLUG, "vocab-index", index_path.parent, run,
                                     paid=False)
    except JobBusy:
        pass                     # already building: the page shows it
    return RedirectResponse("/setup", status_code=303)
