import asyncio
from datetime import datetime, timedelta, UTC
from pathlib import Path

import pytest

from citation_verify.cache import CitationCache
from citation_verify.models import CanonicalRecord, CitationQuery, VerificationRecord


def _make_record(pmid="38564681", status="verified", ttl_days=90, when=None):
    canonical = CanonicalRecord(
        pmid=pmid, doi="10.1200/JCO.23.01030", title="Patterns of Trial Enrollment",
        authors=["Unger JM"], journal="J Clin Oncol", year=2024,
        publication_type=["Journal Article"],
    )
    return VerificationRecord(
        query=CitationQuery(raw=f"PMID:{pmid}", hints={"pmid": pmid}),
        status=status, canonical=canonical, source_of_truth="pubmed",
        confidence="high", warnings=[], diff=None,
        cache_hit=False, fetched_at=when or datetime.now(UTC),
    )


async def test_cache_roundtrip(tmp_path):
    cache = CitationCache(tmp_path / "test.db")
    await cache.init()
    rec = _make_record()
    await cache.write(rec)
    loaded = await cache.read("pmid:38564681")
    assert loaded is not None
    assert loaded.canonical.pmid == "38564681"
    assert loaded.cache_hit is True


async def test_cache_miss_returns_none(tmp_path):
    cache = CitationCache(tmp_path / "test.db")
    await cache.init()
    assert await cache.read("pmid:99999999") is None


async def test_cache_ttl_expiry(tmp_path):
    cache = CitationCache(tmp_path / "test.db")
    await cache.init()
    stale = _make_record(when=datetime.now(UTC) - timedelta(days=200))
    await cache.write(stale)
    fresh = await cache.read("pmid:38564681")
    assert fresh is None  # stale, treated as miss


async def test_cache_retraction_never_expires(tmp_path):
    cache = CitationCache(tmp_path / "test.db")
    await cache.init()
    rec = _make_record()
    rec.canonical.publication_type = ["Journal Article", "Retracted Publication"]
    very_old = datetime.now(UTC) - timedelta(days=10_000)
    rec.fetched_at = very_old
    await cache.write(rec)
    loaded = await cache.read("pmid:38564681")
    assert loaded is not None  # retraction TTL = infinite
    assert "Retracted Publication" in loaded.canonical.publication_type


async def test_cache_corruption_recovers(tmp_path):
    db_path = tmp_path / "test.db"
    db_path.write_bytes(b"garbage not a sqlite file")
    cache = CitationCache(db_path)
    await cache.init()  # should detect, move corrupt file aside, recreate
    corrupted = list(tmp_path.glob("test.db.corrupted.*"))
    assert len(corrupted) == 1
    assert await cache.read("pmid:1") is None  # fresh empty DB
