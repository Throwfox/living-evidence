"""Shared async HTTP helper. Centralizes retries, rate-limit honoring,
and rate-limiter acquisition for all sources."""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

import httpx

from citation_verify.ratelimit import get_limiter

log = logging.getLogger("citation_verify.http")


class HttpFailure(Exception):
    """Raised when HTTP request fails after retries or non-retryable 4xx."""


_client: Optional[httpx.AsyncClient] = None
_client_loop_id: Optional[int] = None


def _client_instance() -> httpx.AsyncClient:
    """Return an AsyncClient bound to the currently running event loop.
    Rebuilds if the loop has changed (e.g., pytest-asyncio fresh loop per test,
    Jupyter kernel restart). Production single-loop usage is unaffected."""
    global _client, _client_loop_id
    try:
        loop = asyncio.get_running_loop()
        loop_id = id(loop)
    except RuntimeError:
        # No running loop yet; will be set on first acquire under one
        loop_id = None

    if _client is None or _client_loop_id != loop_id:
        _client = httpx.AsyncClient(timeout=30.0, follow_redirects=True)
        _client_loop_id = loop_id
    return _client


async def fetch_with_retry(
    method: str,
    url: str,
    source: str,
    *,
    max_retries: int = 3,
    base_backoff: float = 1.0,
    headers: Optional[dict] = None,
    params: Optional[dict] = None,
) -> httpx.Response:
    await get_limiter(source).acquire()
    client = _client_instance()
    last_exc: Optional[Exception] = None
    for attempt in range(max_retries + 1):
        try:
            resp = await client.request(method, url, headers=headers, params=params)
        except (httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError) as e:
            last_exc = e
            if attempt < max_retries:
                await asyncio.sleep(base_backoff * (2 ** attempt))
                continue
            raise HttpFailure(f"{source}: {e}") from e

        if resp.status_code == 429:
            retry_after = float(resp.headers.get("Retry-After", "60"))
            if attempt < max_retries:
                await asyncio.sleep(max(retry_after, base_backoff))
                continue
            raise HttpFailure(f"{source}: 429 after retries")

        if 500 <= resp.status_code < 600:
            if attempt < max_retries:
                await asyncio.sleep(base_backoff * (2 ** attempt))
                continue
            raise HttpFailure(f"{source}: {resp.status_code} after retries")

        if 400 <= resp.status_code < 500:
            raise HttpFailure(f"{source}: {resp.status_code} {resp.text[:200]}")

        return resp

    raise HttpFailure(f"{source}: exhausted retries") from last_exc


async def close() -> None:
    global _client, _client_loop_id
    if _client is not None:
        await _client.aclose()
        _client = None
        _client_loop_id = None
