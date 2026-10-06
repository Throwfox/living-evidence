"""Load API keys from the skill's own `.env` (skills/literature-search/.env).

Minimal KEY=VALUE reader - no python-dotenv dependency. Variables already
set in the real environment always win, and empty values are skipped, so the
committed-template placeholder `ELSEVIER_API_KEY=` never counts as a key.
"""
from __future__ import annotations

import os
import re
from collections.abc import MutableMapping
from pathlib import Path

SKILL_ENV_PATH = Path(__file__).resolve().parents[1] / ".env"


def load_env_file(path: str | Path = SKILL_ENV_PATH, environ: MutableMapping[str, str] | None = None) -> list[str]:
    """Set unset vars from `path`; return the names actually loaded."""
    environ = os.environ if environ is None else environ
    p = Path(path)
    if not p.is_file():
        return []
    loaded = []
    for raw in p.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.removeprefix("export ").split("=", 1)
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        else:
            # Unquoted: " #..." starts an inline comment (a bare '#' inside a value doesn't).
            value = re.split(r"(?:^|\s)#", value, maxsplit=1)[0].strip()
        if key and value and not environ.get(key):
            environ[key] = value
            loaded.append(key)
    return loaded
