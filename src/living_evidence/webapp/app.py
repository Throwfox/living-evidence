"""FastAPI app for the living-evidence web UI shell.

Thin wrapper over the existing pipeline functions (same objects `schema/cli.py`
builds from config.json) plus a guided protocol-setup wizard. The long LLM
stages (find, extract) run as background jobs with a polled progress bar
(see jobs.py); the quick ones run synchronously in the request handler.
"""
from __future__ import annotations

import argparse
from pathlib import Path

from fastapi import FastAPI
from fastapi.templating import Jinja2Templates

TEMPLATES_DIR = Path(__file__).parent / "templates"


def create_app(stores_root: str = "stores", config_path: str = "config.json",
               bundles_root: str = "checkpoint-bundles") -> FastAPI:
    app = FastAPI(title="Living Evidence")
    app.state.stores_root = Path(stores_root)
    app.state.config_path = Path(config_path)
    app.state.bundles_root = Path(bundles_root)
    from living_evidence.webapp.jobs import JobRegistry
    app.state.jobs = JobRegistry()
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
                "current_protocol_version": state.protocol.version if state.protocol else None}

    app.state.templates = Jinja2Templates(directory=str(TEMPLATES_DIR),
                                          context_processors=[freshness_context])

    from living_evidence.webapp.routes import (
        checkpoint_transfer, checkpoints, home, overview, protocol, stages,
    )
    app.include_router(home.router)
    app.include_router(overview.router)
    app.include_router(protocol.router)
    app.include_router(stages.router)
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
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    uvicorn.run(create_app(args.stores_root, args.config, args.bundles_root),
                host=args.host, port=args.port)


if __name__ == "__main__":
    run()
