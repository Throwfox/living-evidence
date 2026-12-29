"""FastAPI app for the living-evidence web UI shell.

Thin wrapper over the existing pipeline functions (same objects `schema/cli.py`
builds from config.json) plus a guided protocol-setup wizard. Routes call the
stage functions synchronously in the request handler -- a UX no-op relative
to the CLI, which already blocks the terminal for the same duration.
"""
from __future__ import annotations

import argparse
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from living_evidence.tools.logo import LOGO_DIR
from living_evidence.tools.model_servers import ModelServerError
from living_evidence.webapp.auth import AuthStore

TEMPLATES_DIR = Path(__file__).parent / "templates"


_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}


def is_local_host(host: str) -> bool:
    """True for addresses that only this computer can reach."""
    return (host or "").strip().lower() in _LOCAL_HOSTS


def auth_for_host(host: str, explicit: bool | None = None) -> bool:
    """Sign-in is needed unless the app is bound to this computer only; an
    explicit --auth/--no-auth wins."""
    return explicit if explicit is not None else not is_local_host(host)


def _show_in_finder(path: Path) -> None:
    import subprocess
    subprocess.run(["open", "-R", str(path)], check=False, timeout=10)


def free_port(host: str, start: int = 8000, attempts: int = 50) -> int:
    """The first port from `start` that nothing is listening on."""
    import socket
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    for port in range(start, start + attempts):
        with socket.socket(family, socket.SOCK_STREAM) as probe:
            try:
                probe.bind((host.strip("[]"), port))
            except OSError:
                continue
            return port
    raise OSError(f"no free port between {start} and {start + attempts - 1}")


def _open_browser_later(url: str) -> None:
    """Open the app in the browser once the server has had a moment to start."""
    import threading
    import webbrowser
    threading.Timer(1.0, webbrowser.open, args=[url]).start()


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    return default if value is None else value.strip().lower() in {"1", "true", "yes", "on"}


def create_app(stores_root: str = "stores", config_path: str = "config.json",
               bundles_root: str = "checkpoint-bundles", *,
               auth_enabled: bool | None = None, auth_db_path: str | None = None,
               auth_cookie_secure: bool | None = None, local_only: bool = False,
               pubmed_fetch=None, read_only: bool = False) -> FastAPI:
    """`read_only`: the public copy (demo.py). It has no accounts, answers to any host
    name, and never asks PubMed."""
    if read_only:
        auth_enabled, local_only, pubmed_fetch = False, False, None

    @asynccontextmanager
    async def life(app: FastAPI):
        yield
        app.state.jobs.close()

    app = FastAPI(title="Living Evidence", lifespan=life)
    from living_evidence.webapp import demo
    app.state.read_only = demo.read_settings(config_path) if read_only else None
    app.state.stores_root = Path(stores_root)
    app.state.config_path = Path(config_path)
    app.state.pubmed_fetch = pubmed_fetch   # looks up first authors; None: never asks PubMed
    app.state.models_fetch = None           # Setup asks a model server for its models; None: the real request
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
    app.state.uploads = {}                  # what each project's last upload of PDFs filed

    app.state.local_only = local_only
    app.state.show_file = _show_in_finder if local_only and sys.platform == "darwin" else None

    @app.exception_handler(ModelServerError)
    async def wrong_model_servers(request: Request, exc: ModelServerError):
        return JSONResponse({"detail": str(exc)}, status_code=400)     # nothing was called

    @app.middleware("http")
    async def account_gate(request: Request, call_next):
        request.state.user = None
        if app.state.local_only:
            # Bound to this computer: refuse a request addressed to another host
            # name, so a web page cannot reach the app through a DNS trick.
            host_header = request.headers.get("host") or ""
            name = (host_header.split("]")[0] + "]" if host_header.startswith("[")
                    else host_header.rsplit(":", 1)[0])          # drop the port
            if not is_local_host(name):
                return JSONResponse({"detail": "This app only answers on this computer."},
                                    status_code=400)
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            # With or without sign-in: another site's page may not submit a form
            # here (it could start a paid run).
            fetch_site = request.headers.get("sec-fetch-site", "")
            origin = request.headers.get("origin")
            expected = f"{request.url.scheme}://{request.url.netloc}"
            if fetch_site == "cross-site" or (origin and origin.rstrip("/") != expected.rstrip("/")):
                return JSONResponse({"detail": "Cross-site form submission was refused."}, status_code=403)
        if not app.state.auth_enabled:
            return await call_next(request)
        path = request.url.path.rstrip("/") or "/"
        token = request.cookies.get(app.state.auth_cookie_name)
        if token:
            request.state.user = app.state.auth_store.session_user(token)
        public_paths = {"/login", "/healthz", "/favicon.ico"}
        if path in public_paths or path.startswith("/static/logo/"):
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

    if app.state.read_only:
        demo.install(app, app.state.read_only)

    @app.middleware("http")
    async def no_framing_by_other_sites(request: Request, call_next):
        # Without sign-in, a page framed by another site could be clicked into
        # "Confirm and run"; only the app itself may frame its pages (the
        # Dashboard step frames the project's dashboard).
        response = await call_next(request)
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'self'")
        return response

    @app.get("/healthz", include_in_schema=False)
    def healthz():
        return {"status": "ok"}

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        from fastapi.responses import FileResponse
        return FileResponse(LOGO_DIR / "favicon.ico")

    app.mount("/static/logo", StaticFiles(directory=LOGO_DIR), name="logo")
    from living_evidence.tools.dashboard.render import ASSETS
    app.mount("/dashboard-assets", StaticFiles(directory=ASSETS), name="dashboard-assets")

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

    def read_only_context(request):
        if not app.state.read_only:
            return {"read_only": None}
        projects = [p for p in app.state.stores_root.iterdir() if p.is_dir()] if app.state.stores_root.is_dir() else []
        found = {"read_only": app.state.read_only, "several_projects": len(projects) > 1}
        if slug := request.path_params.get("slug"):
            from living_evidence.tools.dashboard.render import _island, asset_version, tour_data
            base = f"/store/{slug}"
            tour = tour_data("steps", here=request.url.path[len(base):].strip("/"), base=base)
            found.update(tour=tour, tour_island=_island(tour), tour_version=asset_version())
        return found

    from living_evidence.webapp.view_mode import view_context
    app.state.templates = Jinja2Templates(directory=str(TEMPLATES_DIR),
                                          context_processors=[freshness_context, account_context, view_context, read_only_context])
    from living_evidence.webapp.pipeline import STEPS
    app.state.templates.env.globals["pipeline_steps"] = STEPS      # the side menu

    from living_evidence.webapp.routes import (
        auth, dashboard, fulltext, home, overview, pipeline, protocol, saved, setup, stages,
    )
    from living_evidence.tools.step_summary import article_link, without_ids
    app.state.templates.env.globals["article_link"] = article_link
    app.include_router(auth.router)
    app.include_router(home.router)
    app.include_router(overview.router)
    app.include_router(protocol.router)
    app.include_router(dashboard.router)       # before the older stage pages, which share an address
    app.include_router(stages.router)
    app.include_router(fulltext.router)        # before the steps' own addresses
    app.include_router(pipeline.router)
    app.include_router(setup.router)
    app.include_router(saved.router)
    app.state.templates.env.filters.update(
        size=saved.size, local_time=saved.local_time, local_date=saved.local_date,
        # A paper's own words: whole in the app, an excerpt in the public copy.
        passage=lambda text, near=None: (demo.passage(text, app.state.read_only.passage_words, near)
                                         if app.state.read_only else text or ""),
        # What a model said, without the numbers of findings that a visitor cannot open.
        said=lambda text: without_ids(text) if app.state.read_only else text or "")
    return app


app = create_app()


def _holds_keys(config_path: str) -> bool:
    from living_evidence.tools.config import load_config
    from living_evidence.tools.dashboard.public import _secrets
    try:
        return bool(_secrets(load_config(config_path)))
    except (OSError, ValueError):
        return False


def run(argv: list[str] | None = None) -> None:
    """Start the app: on this computer by default (no sign-in, browser opens)."""
    import uvicorn
    parser = argparse.ArgumentParser(prog="living-evidence-ui")
    parser.add_argument("--stores-root", default="stores")
    parser.add_argument("--config", default="config.json")
    parser.add_argument("--bundles-root", default="checkpoint-bundles")
    parser.add_argument("--host", default="127.0.0.1",
                        help="127.0.0.1 (default) keeps the app on this computer, with no sign-in")
    parser.add_argument("--port", type=int, default=None,
                        help="default: 8000, or the next free port")
    parser.add_argument("--auth", action=argparse.BooleanOptionalAction, default=None,
                        help="require sign-in (default: only when the host is not this computer)")
    parser.add_argument("--auth-db", default=None,
                        help="SQLite account database (default: sibling of stores root)")
    parser.add_argument("--cookie-secure", action=argparse.BooleanOptionalAction, default=None,
                        help="send the session cookie over HTTPS only (default: true)")
    parser.add_argument("--open", action=argparse.BooleanOptionalAction, default=True,
                        help="open the browser (default: yes, when on this computer)")
    parser.add_argument("--demo", action="store_true",
                        help="a public copy that can only be read: no sign-in, and every request that "
                             "would run or change something is refused (docs/demo-server.md)")
    args = parser.parse_args(argv)
    if args.demo and args.auth:
        parser.error("--demo has no sign-in: leave out --auth")
    local = is_local_host(args.host)
    port = args.port if args.port is not None else free_port(args.host, 8000)
    from living_evidence.tools.sources.pubmed import _default_fetch
    app_instance = create_app(args.stores_root, args.config, args.bundles_root,
                              auth_enabled=auth_for_host(args.host, args.auth),
                              auth_db_path=args.auth_db, auth_cookie_secure=args.cookie_secure,
                              local_only=local,
                              pubmed_fetch=_default_fetch, read_only=args.demo)
    shown = f"[{args.host}]" if ":" in args.host and not args.host.startswith("[") else args.host
    url = f"http://{shown}:{port}/"
    print(f"Living Evidence{', read-only demo' if args.demo else ''}: {url}  (Ctrl+C to stop)")
    if args.demo and _holds_keys(args.config):
        print(f"The demo uses no keys. Take them out of {args.config}, or start it with a settings file of its own.")
    if args.open and local:
        _open_browser_later(url)
    uvicorn.run(app_instance, host=args.host, port=port)


if __name__ == "__main__":
    run()
