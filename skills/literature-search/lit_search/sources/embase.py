"""Embase source adapter - wraps data_source/embase/embase_search.py.

Loaded by file path (not a normal package import) since data_source/*/*.py
scripts stay directly callable from the guides too - see the design spec's
"Architecture" section for why the scripts aren't duplicated into this
package.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_SCRIPT_PATH = Path(__file__).resolve().parents[2] / "data_source" / "embase" / "embase_search.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("embase_search", _SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def search(query: str, *, max_results: int = 500) -> list[dict]:
    return _load_module().search_api(query, max_results)


def parse_ris(path: str) -> list[dict]:
    return _load_module().parse_ris(path)
