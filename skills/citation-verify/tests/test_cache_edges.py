import sqlite3
from datetime import datetime, timedelta, UTC

from citation_verify.cache import CitationCache
from tests.test_cache import _make_record


async def test_corrupted_canonical_json_returns_none(tmp_path):
    cache = CitationCache(tmp_path / "test.db")
    await cache.init()
    rec = _make_record()
    await cache.write(rec)
    db = sqlite3.connect(cache.db_path)
    try:
        db.execute(
            "UPDATE records SET canonical_json = ? WHERE cache_key = ?",
            ("{not valid json", "pmid:38564681"),
        )
        db.commit()
    finally:
        db.close()

    loaded = await cache.read("pmid:38564681")

    assert loaded is None


async def test_prune_stale_removes_only_expired(tmp_path):
    cache = CitationCache(tmp_path / "test.db")
    await cache.init()
    stale = _make_record(pmid="11111111", when=datetime.now(UTC) - timedelta(days=200))
    fresh = _make_record(pmid="22222222", when=datetime.now(UTC))
    await cache.write(stale)
    await cache.write(fresh)

    deleted = await cache.prune_stale()

    assert deleted == 1
    assert await cache.read("pmid:11111111") is None
    assert await cache.read("pmid:22222222") is not None


async def test_read_by_query_finds_via_query_hash(tmp_path):
    cache = CitationCache(tmp_path / "test.db")
    await cache.init()
    rec = _make_record()
    rec.query.raw = "Unger 2024 JCO"
    await cache.write(rec)

    loaded = await cache.read_by_query("Unger 2024 JCO")

    assert loaded is not None
    assert loaded.canonical.pmid == "38564681"


async def test_stats_counts_retracted(tmp_path):
    cache = CitationCache(tmp_path / "test.db")
    await cache.init()
    normal = _make_record(pmid="11111111")
    retracted = _make_record(pmid="22222222")
    retracted.canonical.publication_type = ["Journal Article", "Retracted Publication"]
    await cache.write(normal)
    await cache.write(retracted)

    stats = await cache.stats()

    assert stats == {"total_rows": 2, "retracted_rows": 1}
