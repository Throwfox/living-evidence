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


def create_app(stores_root: str = "stores", config_path: str = "config.json") -> FastAPI:
    app = FastAPI(title="Living Evidence")
    app.state.stores_root = Path(stores_root)
    app.state.config_path = Path(config_path)
    app.state.templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    from living_evidence.webapp.jobs import JobRegistry
    app.state.jobs = JobRegistry()

    from living_evidence.webapp.routes import home, overview, protocol, stages, checkpoints
    app.include_router(home.router)
    app.include_router(overview.router)
    app.include_router(protocol.router)
    app.include_router(stages.router)
    app.include_router(checkpoints.router)
    return app


app = create_app()


def run() -> None:
    import uvicorn
    parser = argparse.ArgumentParser(prog="living-evidence-ui")
    parser.add_argument("--stores-root", default="stores")
    parser.add_argument("--config", default="config.json")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    uvicorn.run(create_app(args.stores_root, args.config), host=args.host, port=args.port)


if __name__ == "__main__":
    run()
