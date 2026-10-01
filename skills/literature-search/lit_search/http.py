"""Header-aware HTTP helpers shared by the API-backed source adapters.

Adapters take an injected `get(url, params, headers)` so tests never touch
the network (see this repo's CLAUDE.md "Testing conventions"). The urllib_*
functions are the real implementations scripts/cli.py passes in; they are
deliberately untested here, same as cli.py's existing _http_get_json.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

RETRYABLE = frozenset({429, 500, 502, 503, 504})


class HttpError(Exception):
    def __init__(self, status: int, message: str = ""):
        super().__init__(f"HTTP {status}: {message}" if message else f"HTTP {status}")
        self.status = status


class AuthError(Exception):
    """401/403 - credentials missing, wrong, or not entitled. Never retried."""


def get_with_retry(get, url, params, headers, *, sleep, retries: int = 3, backoff: float = 2.0):
    for attempt in range(retries + 1):
        try:
            return get(url, params, headers)
        except HttpError as e:
            if e.status in (401, 403):
                raise AuthError(str(e)) from e
            if e.status not in RETRYABLE or attempt == retries:
                raise
            sleep(backoff * (2 ** attempt))
    raise AssertionError("unreachable")


def urllib_get_text(url: str, params: dict, headers: dict, *, timeout: float = 60) -> str:
    req = urllib.request.Request(f"{url}?{urllib.parse.urlencode(params)}", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        raise HttpError(e.code, e.read().decode("utf-8", "replace")[:500]) from e


def urllib_get_json(url: str, params: dict, headers: dict, *, timeout: float = 30) -> dict:
    return json.loads(urllib_get_text(url, params, headers, timeout=timeout))
