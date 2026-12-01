"""Config access for the citation verifier.

Shared keys (NCBI key, Crossref contact address, ...) are read from
``config.json`` in the tool's home directory, and the lookup cache lives under
the same directory. The home directory is ``$OBSIDIAN_VAULT`` when that is set
(the tool began life inside an Obsidian vault, and living-evidence points it at
its own repo), otherwise ``~/.citation-verify``.

The file is optional: without it, lookups run with no API key and no contact
address. Keys themselves are never read from environment variables.
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any


def vault_path() -> Path:
    override = os.environ.get("OBSIDIAN_VAULT")
    return Path(override) if override else Path.home() / ".citation-verify"


@lru_cache(maxsize=1)
def load_config() -> dict[str, Any]:
    path = vault_path() / "config.json"
    if not path.exists():
        raise FileNotFoundError(f"vault config.json not found at {path}")
    with path.open("r") as fh:
        return json.load(fh)


_PLACEHOLDERS = frozenset({"REPLACE_ME"})


def get(key: str, default: Any = None) -> Any:
    """Top-level key access. A placeholder left over from an example config
    counts as unset, so it is never sent to a service as a real key."""
    try:
        value = load_config().get(key, default)
    except FileNotFoundError:
        return default
    if isinstance(value, str) and value.strip() in _PLACEHOLDERS:
        return default
    return value


def section(name: str) -> dict[str, Any]:
    """Nested section access. Returns {} if the section or the file is missing."""
    try:
        return load_config().get(name, {}) or {}
    except FileNotFoundError:
        return {}


def invalidate_cache() -> None:
    """Test helper — drop the lru_cache so monkeypatched env takes effect."""
    load_config.cache_clear()
