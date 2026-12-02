"""Reading config.json.

`config.example.json` ships with placeholder values so a new user can see which
keys exist. A copy that has not been filled in must behave like a config with
no keys at all: a placeholder is never sent to a service as if it were real.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

PLACEHOLDERS = frozenset({"REPLACE_ME"})


def strip_placeholders(cfg: Any) -> Any:
    """Drop top-level values that are still placeholders. Anything that is not
    a JSON object is returned unchanged for the caller to reject."""
    if not isinstance(cfg, dict):
        return cfg
    return {key: value for key, value in cfg.items()
            if not (isinstance(value, str) and value.strip() in PLACEHOLDERS)}


def load_config(path: str | Path) -> dict[str, Any]:
    """Parse the config file; {} when it does not exist.

    Raises ValueError (with the file name) when the file is not valid JSON or
    is not a JSON object. Top-level values that are placeholders are dropped.
    """
    path = Path(path)
    if not path.exists():
        return {}
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(cfg, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return strip_placeholders(cfg)
