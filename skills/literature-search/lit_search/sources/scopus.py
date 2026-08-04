"""Scopus source adapter - wraps data_source/scopus/scopus_client.py."""
from __future__ import annotations

import asyncio
import importlib.util
import os
import sys
from pathlib import Path

_SCRIPT_PATH = Path(__file__).resolve().parents[2] / "data_source" / "scopus" / "scopus_client.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("scopus_client", _SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses' postponed-annotation lookup needs this
    spec.loader.exec_module(module)
    return module


def search(query: str, *, max_results: int = 500) -> list[dict]:
    mod = _load_module()
    api_key = os.environ.get("SCOPUS_API_KEY", "")
    inst_token = os.environ.get("SCOPUS_INSTTOKEN")

    async def _run() -> list[dict]:
        async with mod.ScopusClient(api_key, inst_token=inst_token) as client:
            total = await client.count(query)
            hits = await client.search(query, max_results=min(max_results, total))
        return [mod._to_common(h) for h in hits]

    return asyncio.run(_run())
