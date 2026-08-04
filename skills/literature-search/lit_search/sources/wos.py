"""Web of Science source adapter - parses browser-exported files.

WoS has no public REST API; producing the export itself requires the
chrome-devtools MCP + an active institutional browser session (see
data_source/wos/guide.md). This module only owns parsing that export into
the common record format, not driving the browser.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_SCRIPT_PATH = Path(__file__).resolve().parents[2] / "data_source" / "wos" / "wos_export.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("wos_export", _SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def parse_export(path: str) -> list[dict]:
    mod = _load_module()
    return mod.parse_ris_export(path) if path.endswith(".ris") else mod.parse_json_export(path)
