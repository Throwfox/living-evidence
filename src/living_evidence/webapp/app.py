"""FastAPI app for the living-evidence web UI shell.

Thin wrapper over the existing pipeline functions (same objects `schema/cli.py`
builds from config.json) plus a guided protocol-setup wizard. Routes call the
stage functions synchronously in the request handler -- a UX no-op relative
to the CLI, which already blocks the terminal for the same duration.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from living_evidence.webapp.auth import AuthStore

TEMPLATES_DIR = Path(__file__).parent / "templates"


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    return default if value is None else value.strip().lower() in {"1", "true", "yes", "on"}


def create_app(stores_root: str = "stores", config_path: str = "config.json",
               bundles_root: str = "checkpoint-bundles", *,
               auth_enabled: bool | None = None, auth_db_path: str | None = None,
               auth_cookie_secure: bool | None = None) -> FastAPI:
    app = FastAPI(title="Living Evidence")
    app.state.stores_root = Path(stores_root)
    app.state.config_path = Path(config_path)
    app.state.bundles_root = Path(bundles_root)
    app.state.auth_enabled = (_env_bool("LE_AUTH_ENABLED", False)
                              if auth_enabled is None else auth_enabled)
    default_auth_db = app.state.stores_root.parent / "auth.sqlite3"
    app.state.auth_db_path = Path(auth_db_path or os.getenv("LE_AUTH_DB", str(default_auth_db)))
    app.state.auth_cookie_name = os.getenv("LE_AUTH_COOKIE", "le_session")
    app.state.auth_cookie_secure = (_env_bool("LE_COOKIE_SECURE", True)
                                    if auth_cookie_secure is None else auth_cookie_secure)
    app.state.auth_store = AuthStore(app.state.auth_db_path) if app.state.auth_enabled else None
    from living_evidence.webapp.jobs import JobRegistry
    app.state.jobs = JobRegistry()          # background runs, one per project

    @app.middleware("http")
    async def account_gate(request: Request, call_next):
        request.state.user = None
        if not app.state.auth_enabled:
            return await call_next(request)
        path = request.url.path.rstrip("/") or "/"
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            fetch_site = request.headers.get("sec-fetch-site", "")
            origin = request.headers.get("origin")
            expected = f"{request.url.scheme}://{request.url.netloc}"
            if fetch_site == "cross-site" or (origin and origin.rstrip("/") != expected.rstrip("/")):
                return JSONResponse({"detail": "Cross-site form submission was refused."}, status_code=403)
        token = request.cookies.get(app.state.auth_cookie_name)
        if token:
            request.state.user = app.state.auth_store.session_user(token)
        public_paths = {"/login", "/healthz"}
        if path in public_paths:
            return await call_next(request)
        if request.state.user is None:
            if request.method in {"GET", "HEAD"}:
                target = request.url.path
                if request.url.query:
                    target += "?" + request.url.query
                return RedirectResponse(f"/login?next={quote(target, safe='')}", status_code=303)
            return JSONResponse({"detail": "Sign in is required."}, status_code=401)
        if request.state.user["must_change_password"] and path not in {"/account/password", "/logout"}:
            return RedirectResponse("/account/password", status_code=303)
        return await call_next(request)

    @app.get("/healthz", include_in_schema=False)
    def healthz():
        return {"status": "ok"}

    def freshness_context(request):
        slug = request.path_params.get("slug")
        if not slug:
            return {}
        from living_evidence.tools.state.io import load_state
        try:
            state = load_state(app.state.stores_root / slug)
        except (OSError, ValueError):
            return {}
        return {"results_need_refresh": bool(state.protocol_changed_at and (
            any(phase.last_run and phase.last_run < state.protocol_changed_at
                for name, phase in state.phases.items() if name in {"find", "extract", "normalize", "aggregate", "mismatch", "fidelity"}) or
            ((app.state.stores_root / slug / "dashboard.html").exists() and
             state.dashboard_protocol_version != state.protocol.version))),
                "current_protocol_version": state.protocol.version if state.protocol else None,
                "demo_mode": state.demo_mode,
                "demo_description": state.demo_description,
                "demo_kind": state.demo_kind,
                "demo_replay_stage": state.demo_replay_stage}

    def account_context(request):
        return {"current_user": getattr(request.state, "user", None),
                "auth_enabled": app.state.auth_enabled}

    app.state.templates = Jinja2Templates(directory=str(TEMPLATES_DIR),
                                          context_processors=[freshness_context, account_context])

    from living_evidence.webapp.routes import (
        auth, checkpoint_transfer, checkpoints, home, overview, pipeline, protocol, setup, stages,
    )
    app.include_router(auth.router)
    app.include_router(home.router)
    app.include_router(overview.router)
    app.include_router(protocol.router)
    app.include_router(stages.router)
    app.include_router(pipeline.router)
    app.include_router(setup.router)
    app.include_router(checkpoints.router)
    app.include_router(checkpoint_transfer.router)
    return app


app = create_app()


def run() -> None:
    import uvicorn
    parser = argparse.ArgumentParser(prog="living-evidence-ui")
    parser.add_argument("--stores-root", default="stores")
    parser.add_argument("--config", default="config.json")
    parser.add_argument("--bundles-root", default="checkpoint-bundles")
    parser.add_argument("--auth", action=argparse.BooleanOptionalAction, default=None,
                        help="enable application sign-in (default: LE_AUTH_ENABLED)")
    parser.add_argument("--auth-db", default=None,
                        help="SQLite account database (default: sibling of stores root)")
    parser.add_argument("--cookie-secure", action=argparse.BooleanOptionalAction, default=None,
                        help="send the session cookie over HTTPS only (default: true)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    uvicorn.run(create_app(args.stores_root, args.config, args.bundles_root,
                           auth_enabled=args.auth, auth_db_path=args.auth_db,
                           auth_cookie_secure=args.cookie_secure),
                host=args.host, port=args.port)


if __name__ == "__main__":
    run()
