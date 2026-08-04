"""CSV/Excel database source adapter - wraps data_source/database/search_database.py."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_SCRIPT_PATH = Path(__file__).resolve().parents[2] / "data_source" / "database" / "search_database.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("search_database", _SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def search(db_path: str, pico: dict, *, min_combined: float = 8.0) -> list[dict]:
    """pico: {'P': [...], 'I': [...], 'C': [...], 'O': [...], 'DS': [...]} keyword lists."""
    mod = _load_module()
    df = mod.load_database(db_path)
    results = mod.search_and_score(df, pico)
    if results.empty:
        return []
    results = results[results["combined_score"] >= min_combined]
    return results.to_dict(orient="records")
