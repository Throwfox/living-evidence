"""Module-level singleton token-bucket rate limiters per upstream source.

Shared between CLI and Python module within the same process.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

from citation_verify import config


@dataclass
class TokenBucket:
    rate_per_sec: float
    capacity: float
    _tokens: float = field(init=False)
    _last: float = field(init=False)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def __post_init__(self) -> None:
        self._tokens = self.capacity
        self._last = time.monotonic()

    async def acquire(self, n: float = 1.0) -> None:
        async with self._lock:
            while True:
                now = time.monotonic()
                self._tokens = min(
                    self.capacity,
                    self._tokens + (now - self._last) * self.rate_per_sec,
                )
                self._last = now
                if self._tokens >= n:
                    self._tokens -= n
                    return
                wait = (n - self._tokens) / self.rate_per_sec
                await asyncio.sleep(wait)


_limiters: dict[str, TokenBucket] = {}


def get_limiter(source: str) -> TokenBucket:
    if source in _limiters:
        return _limiters[source]
    if source == "pubmed":
        has_key = bool(config.get("ncbi_api_key"))
        bucket = TokenBucket(rate_per_sec=10 if has_key else 3, capacity=10 if has_key else 3)
    elif source == "crossref":
        bucket = TokenBucket(rate_per_sec=50, capacity=50)
    elif source in ("nap", "bookshelf", "doi_org"):
        bucket = TokenBucket(rate_per_sec=5, capacity=5)
    else:
        bucket = TokenBucket(rate_per_sec=5, capacity=5)
    _limiters[source] = bucket
    return bucket
