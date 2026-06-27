"""Vault config.json access.

Single source of truth for shared keys (NCBI, Crossref mailto, etc.).
Per vault CLAUDE.md: never hardcode secrets, never fall back to env vars
for keys themselves — only the vault path.
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

DEFAULT_VAULT = Path(
    "/Users/bianjiang/Library/Mobile Documents/iCloud~md~obsidian/Documents/ji0ng.bi0n"
)


def vault_path() -> Path:
    return Path(os.environ.get("OBSIDIAN_VAULT", DEFAULT_VAULT))


@lru_cache(maxsize=1)
def load_config() -> dict[str, Any]:
    path = vault_path() / "config.json"
    if not path.exists():
        raise FileNotFoundError(f"vault config.json not found at {path}")
    with path.open("r") as fh:
        return json.load(fh)


def get(key: str, default: Any = None) -> Any:
    """Top-level key access."""
    try:
        return load_config().get(key, default)
    except FileNotFoundError:
        return default


def section(name: str) -> dict[str, Any]:
    """Nested section access. Returns {} if missing."""
    return load_config().get(name, {}) or {}


def invalidate_cache() -> None:
    """Test helper — drop the lru_cache so monkeypatched env takes effect."""
    load_config.cache_clear()
