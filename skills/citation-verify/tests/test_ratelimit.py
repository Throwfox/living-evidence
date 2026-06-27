import asyncio
import time
import pytest
from citation_verify.ratelimit import TokenBucket, get_limiter


async def test_token_bucket_allows_burst_up_to_capacity():
    bucket = TokenBucket(rate_per_sec=10, capacity=10)
    start = time.monotonic()
    for _ in range(10):
        await bucket.acquire()
    assert time.monotonic() - start < 0.05  # all instantaneous


async def test_token_bucket_throttles_after_burst():
    bucket = TokenBucket(rate_per_sec=10, capacity=5)
    start = time.monotonic()
    for _ in range(10):  # 5 burst + 5 throttled
        await bucket.acquire()
    elapsed = time.monotonic() - start
    assert elapsed >= 0.4  # ~5 tokens at 10/s = 0.5s, allow slack


async def test_singleton_limiter_per_source():
    a = get_limiter("pubmed")
    b = get_limiter("pubmed")
    c = get_limiter("crossref")
    assert a is b
    assert a is not c


async def test_pubmed_rate_with_api_key(monkeypatch):
    from citation_verify import config
    monkeypatch.setattr(config, "get", lambda k, default=None: "FAKE_KEY" if k == "ncbi_api_key" else default)
    from citation_verify import ratelimit
    ratelimit._limiters.clear()
    bucket = get_limiter("pubmed")
    assert bucket.rate_per_sec == 10


async def test_pubmed_rate_without_api_key(monkeypatch):
    from citation_verify import config
    monkeypatch.setattr(config, "get", lambda k, default=None: default)
    from citation_verify import ratelimit
    ratelimit._limiters.clear()
    bucket = get_limiter("pubmed")
    assert bucket.rate_per_sec == 3
