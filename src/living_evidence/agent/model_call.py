"""Sending one chat request to the server its model is on.

OpenRouter gets the request exactly as the client built it, once: each client has its own
retries. Another server (`model_servers` in config.json) gets it without the fields only
OpenRouter knows, and two answers are handled here for every client alike:

- 400 to a request with a `response_format`: asked again once without it. The clients read
  the JSON out of the reply's text either way.
- 429 (too many requests) and 5xx: asked again after longer and longer waits.
"""
from __future__ import annotations

import inspect
import json
import time
from collections.abc import Callable, Mapping
from functools import partial
from typing import Any
from urllib.error import HTTPError

from living_evidence.tools.model_servers import ModelAccess

Post = Callable[[str, dict, bytes], bytes]
WAITS = (2, 4, 8, 16, 30)                      # seconds; together a minute, so a limit per minute passes
LONGEST_WAIT = 60                              # whatever the server's Retry-After says


def as_access(key_or_access: str | ModelAccess) -> ModelAccess:
    """A plain key means OpenRouter for every model."""
    return key_or_access if isinstance(key_or_access, ModelAccess) else ModelAccess(key_or_access)


def _wait(planned: float, error: HTTPError) -> float:
    try:
        asked = float((error.headers or {}).get("Retry-After") or 0)
    except (TypeError, ValueError):            # a date, or nothing usable
        asked = 0.0
    return min(max(planned, asked), LONGEST_WAIT)


def _with_timeout(post: Post, seconds: float) -> Post:
    """The real transport takes a time limit; a test's stand-in need not."""
    try:
        takes_it = "timeout" in inspect.signature(post).parameters
    except (TypeError, ValueError):
        takes_it = False
    return partial(post, timeout=seconds) if takes_it else post


def send_chat(post: Post, access: ModelAccess, payload: Mapping[str, Any], *,
              sleep: Callable[[float], None] | None = None) -> bytes:
    """Send `payload` to the server of its model and return the reply's body. Whatever
    `post` raises is raised here too, once the retries above are used up."""
    model = payload["model"]
    route = access.route(model)
    if route.server is None:
        return post(route.url, dict(route.headers), json.dumps(payload).encode())
    post = _with_timeout(post, route.server.timeout)
    body = route.fields(payload)
    if model in access.without_format:
        body.pop("response_format", None)
    dropped, waits = False, iter(WAITS)
    while True:
        try:
            raw = post(route.url, dict(route.headers), json.dumps(body).encode())
        except HTTPError as error:
            if error.code == 400 and "response_format" in body:
                del body["response_format"]
                dropped = True
                continue
            planned = next(waits, None) if error.code == 429 or error.code >= 500 else None
            if planned is None:
                raise
            (sleep or time.sleep)(_wait(planned, error))
            continue
        if dropped:                            # it was the format, not the request
            access.without_format.add(model)
        return raw
