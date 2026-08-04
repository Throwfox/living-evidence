"""Paperclip source adapter - thin subprocess wrapper over the `paperclip` CLI.

Paperclip's search flow (searches -> filter -> map) is inherently multi-step
and LLM-orchestrated (see data_source/paperclip/guide.md) - there's no single
deterministic "search(query) -> records" call to make, unlike the API-backed
sources. This module only wraps the one piece that is deterministic: the
availability check.
"""
from __future__ import annotations

import subprocess


def is_authenticated() -> bool:
    try:
        result = subprocess.run(
            ["paperclip", "config"], capture_output=True, text=True, timeout=10,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False
    return "Auth: ✓" in result.stdout
