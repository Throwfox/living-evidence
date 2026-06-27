import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from citation_verify.models import CanonicalRecord, CitationQuery
from citation_verify.verifier import Verifier
from tests.test_verifier import _canonical


async def test_parallel_requests_same_key_dedupe(tmp_path):
    verifier = Verifier(cache_dir=tmp_path)
    call_count = 0

    async def slow_lookup(q):
        nonlocal call_count
        call_count += 1
        await asyncio.sleep(0.05)
        return _canonical()

    with patch("citation_verify.verifier.pubmed.lookup", new=slow_lookup):
        q = CitationQuery(raw="PMID:38564681", hints={"pmid": "38564681"})
        results = await asyncio.gather(*[verifier.verify(q) for _ in range(10)])
    assert call_count == 1
    assert all(r.status == "verified" for r in results)


async def test_parallel_requests_propagate_exception(tmp_path):
    """Codex Q2 hotfix: exceptions raised outside the per-source try/except
    (e.g. cache.write failure) must propagate identically to all in-flight
    awaiters — none should silently return None or a stale record."""
    verifier = Verifier(cache_dir=tmp_path)
    pubmed_call_count = 0

    async def counted_lookup(q):
        nonlocal pubmed_call_count
        pubmed_call_count += 1
        await asyncio.sleep(0.05)
        return _canonical()

    async def boom_write(record):
        raise RuntimeError("cache write simulated failure")

    with patch("citation_verify.verifier.pubmed.lookup", new=counted_lookup), \
         patch.object(verifier.cache, "write", new=boom_write):
        q = CitationQuery(raw="PMID:38564681", hints={"pmid": "38564681"})
        results = await asyncio.gather(
            *[verifier.verify(q) for _ in range(5)],
            return_exceptions=True,
        )

    # Exactly one upstream call (dedup held)
    assert pubmed_call_count == 1, (
        f"expected 1 upstream call, got {pubmed_call_count}"
    )
    # All 5 coroutines must raise RuntimeError — none should return None or a record
    runtime_errors = [r for r in results if isinstance(r, RuntimeError)]
    assert len(runtime_errors) == 5, (
        f"expected all 5 to raise RuntimeError, got: {results}"
    )
    assert all("cache write" in str(r) for r in runtime_errors)
