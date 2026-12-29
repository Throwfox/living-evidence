"""Setup: is this computer ready to run the pipeline? Each check is ok or has a
one-line fix. A key is only ever reported as set, not set or refused, never shown."""
from __future__ import annotations

import json
import urllib.request
from pathlib import Path
from urllib.error import HTTPError

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from living_evidence.tools.config import config_warnings, strip_placeholders
from living_evidence.tools.model_servers import ModelServer, models_for_openrouter, read_servers
from living_evidence.webapp.jobs import JobBusy

router = APIRouter()
SETUP_SLUG = "_setup"          # the index build runs as a job under this name
SERVER_WAIT = 10               # seconds a model server gets to list its models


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
    fix = "Add openrouter_api_key to config.json (a key from openrouter.ai/keys)."
    if not read_servers(cfg)[0]:
        return {"name": "OpenRouter key", "ok": False, "text": "The key is not set.", "fix": fix}
    from living_evidence.tools.schema.steps import models_in_use
    uses: dict[str, list[str]] = {}
    for what, models in models_in_use(cfg).items():
        for model in models_for_openrouter(cfg, models):
            uses.setdefault(model, []).append(what)
    if not uses:
        return {"name": "OpenRouter key", "ok": True, "badge": "not needed",
                "text": "Every model the steps call is on a model server."}
    named = "; ".join(f"{model} ({', '.join(what)})" for model, what in uses.items())
    return {"name": "OpenRouter key", "ok": False,
            "text": f"The key is not set, and no model server lists these models: {named}.",
            "fix": f"Name models of a model server for these steps, or: {fix}"}


def _ask_for_models(url: str, headers: dict, timeout: float) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout) as reply:  # noqa: S310
        return reply.read()


def _check_server(server: ModelServer, fetch) -> dict:
    """Does the server answer, take the key and have the models listed for it? An error's
    own text is never shown: it can repeat what was sent."""
    where = f"model_servers.{server.name}"

    def wrong(text: str, fix: str) -> dict:
        return {"name": f"Model server {server.name}", "ok": False, "text": text, "fix": fix}
    try:
        raw = fetch(f"{server.base_url}/models", server.headers, SERVER_WAIT)
    except HTTPError as exc:
        if exc.code in (401, 403):
            return wrong("It refused the key." if server.api_key else "It asks for a key, and none is set.",
                         f"Correct {where}.api_key in config.json.")
        return wrong(f"Asked for its models, it answered with error {exc.code}.",
                     f"Check {where}.base_url in config.json, or try again later.")
    except (OSError, ValueError):
        return wrong("It does not answer.",
                     f"Check {where}.base_url in config.json, and that this computer can reach the server.")
    try:
        there = {entry["id"] for entry in json.loads(raw)["data"]}
    except (ValueError, KeyError, TypeError):
        return wrong("It answers, but not with a list of models.",
                     f"Check {where}.base_url in config.json; it usually ends in /v1.")
    missing = [model for model in server.models if model not in there]
    if missing:
        return wrong(f"It answers, but does not have {', '.join(missing)}.",
                     f"Correct {where}.models in config.json: the names must be the server's own, letter for letter.")
    count = len(server.models)
    return {"name": f"Model server {server.name}", "ok": True,
            "text": f"It answers and has {'the model' if count == 1 else f'the {count} models'} listed for it."}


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
    fetch = request.app.state.models_fetch or _ask_for_models
    checks = [_check_key(cfg), *(_check_server(server, fetch) for server in read_servers(cfg)[0]),
              _check_settings(config_path), _check_gate(cfg, config_path), _check_index(cfg, config_path),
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
