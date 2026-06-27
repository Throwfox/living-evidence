"""SQLite cache for verified citation records.

Schema, TTL policy, and corruption recovery per DESIGN.md §Caching.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import time
from datetime import datetime, timedelta, UTC
from pathlib import Path
from typing import Optional

import aiosqlite
from pydantic import ValidationError

from citation_verify.models import (
    CanonicalRecord, CitationQuery, VerificationRecord,
)


def ttl_days_for(record: VerificationRecord) -> Optional[int]:
    """Return TTL in days. None = never expire (sticky)."""
    pt = set((record.canonical.publication_type if record.canonical else []) or [])
    if "Retracted Publication" in pt or "Corrigendum" in pt or "Erratum" in pt:
        return None
    if record.status == "metadata_mismatch":
        return None
    if "Preprint" in pt:
        return 30
    if "Book" in pt or "Chapter" in pt:
        return 365
    if record.status in ("missing", "inferred", "stub"):
        return 7
    return 90


SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
    cache_key       TEXT PRIMARY KEY,
    pmid            TEXT,
    doi             TEXT,
    nbk_id          TEXT,
    status          TEXT NOT NULL,
    canonical_json  TEXT,
    source_of_truth TEXT,
    confidence      TEXT,
    warnings_json   TEXT,
    fetched_at      TEXT NOT NULL,
    ttl_days        INTEGER,
    publication_type TEXT
);
CREATE INDEX IF NOT EXISTS idx_pmid ON records(pmid) WHERE pmid IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_doi  ON records(doi)  WHERE doi  IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_nbk  ON records(nbk_id) WHERE nbk_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS query_resolutions (
    query_hash      TEXT PRIMARY KEY,
    cache_key       TEXT NOT NULL REFERENCES records(cache_key),
    resolved_at     TEXT NOT NULL
);
"""


class CitationCache:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)

    async def init(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # Detect corruption synchronously before connecting async
        if self.db_path.exists():
            conn = None
            try:
                conn = sqlite3.connect(self.db_path)
                conn.execute("PRAGMA integrity_check").fetchone()
            except sqlite3.DatabaseError:
                if conn is not None:
                    conn.close()
                    conn = None
                corrupted = self.db_path.with_suffix(
                    f".db.corrupted.{int(time.time())}"
                )
                shutil.move(str(self.db_path), str(corrupted))
            finally:
                if conn is not None:
                    conn.close()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA journal_mode=WAL")
            await db.executescript(SCHEMA)
            await db.commit()

    @staticmethod
    def cache_key_for(canonical: CanonicalRecord) -> str:
        if canonical.pmid:
            return f"pmid:{canonical.pmid}"
        if canonical.doi:
            return f"doi:{canonical.doi.lower()}"
        if canonical.nbk_id:
            return f"nbk:{canonical.nbk_id}"
        sig = f"{canonical.title}|{canonical.year}|{canonical.authors[0] if canonical.authors else ''}"
        return f"sha:{hashlib.sha256(sig.encode()).hexdigest()[:16]}"

    @staticmethod
    def query_hash(raw: str, prefer_corrigendum: bool = False) -> str:
        normalized = raw.strip().lower()
        if prefer_corrigendum:
            normalized = f"{normalized}|prefer_corrigendum"
        return hashlib.sha256(normalized.encode()).hexdigest()

    async def write(self, record: VerificationRecord) -> None:
        if record.query.prefer_corrigendum and record.query.hints.get("pmid"):
            cache_key = f"pmid:{record.query.hints['pmid']}:corr"
        elif record.canonical is None:
            cache_key = f"raw:{self.query_hash(record.query.raw)[:16]}"
        else:
            cache_key = self.cache_key_for(record.canonical)
        # TTL policy is always determined by the record itself; no caller override.
        ttl = ttl_days_for(record)
        canonical_json = (
            record.canonical.model_dump_json() if record.canonical else None
        )
        pt = (
            ",".join(record.canonical.publication_type)
            if record.canonical else None
        )
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """INSERT OR REPLACE INTO records
                (cache_key, pmid, doi, nbk_id, status, canonical_json,
                 source_of_truth, confidence, warnings_json, fetched_at,
                 ttl_days, publication_type)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    cache_key,
                    record.canonical.pmid if record.canonical else None,
                    record.canonical.doi if record.canonical else None,
                    record.canonical.nbk_id if record.canonical else None,
                    record.status,
                    canonical_json,
                    record.source_of_truth,
                    record.confidence,
                    json.dumps(record.warnings),
                    record.fetched_at.isoformat(),
                    ttl,
                    pt,
                ),
            )
            await db.execute(
                """INSERT OR REPLACE INTO query_resolutions
                (query_hash, cache_key, resolved_at) VALUES (?, ?, ?)""",
                (
                    self.query_hash(
                        record.query.raw,
                        prefer_corrigendum=record.query.prefer_corrigendum,
                    ),
                    cache_key,
                    datetime.now(UTC).isoformat(),
                ),
            )
            await db.commit()

    async def read(self, cache_key: str) -> Optional[VerificationRecord]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM records WHERE cache_key = ?", (cache_key,)
            ) as cur:
                row = await cur.fetchone()
        if row is None:
            return None
        fetched_at = datetime.fromisoformat(row["fetched_at"])
        ttl_days = row["ttl_days"]
        if ttl_days is not None:
            if datetime.now(UTC) - fetched_at > timedelta(days=ttl_days):
                return None
        try:
            canonical = (
                CanonicalRecord.model_validate_json(row["canonical_json"])
                if row["canonical_json"]
                else None
            )
        except (ValueError, ValidationError):
            return None
        return VerificationRecord(
            query=CitationQuery(raw=cache_key),
            status=row["status"],
            canonical=canonical,
            source_of_truth=row["source_of_truth"],
            confidence=row["confidence"],
            warnings=json.loads(row["warnings_json"] or "[]"),
            diff=None,
            cache_hit=True,
            fetched_at=fetched_at,
        )

    async def read_by_query(
        self,
        raw: str,
        prefer_corrigendum: bool = False,
    ) -> Optional[VerificationRecord]:
        qhash = self.query_hash(raw, prefer_corrigendum=prefer_corrigendum)
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                "SELECT cache_key FROM query_resolutions WHERE query_hash = ?", (qhash,),
            ) as cur:
                row = await cur.fetchone()
        if row is None:
            return None
        return await self.read(row[0])

    async def stats(self) -> dict:
        async with aiosqlite.connect(self.db_path) as db:
            total = (await (await db.execute("SELECT COUNT(*) FROM records")).fetchone())[0]
            retracted = (
                await (
                    await db.execute(
                        "SELECT COUNT(*) FROM records WHERE publication_type LIKE '%Retracted%'"
                    )
                ).fetchone()
            )[0]
        return {"total_rows": total, "retracted_rows": retracted}

    async def prune_stale(self) -> int:
        deleted = 0
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT cache_key, fetched_at, ttl_days FROM records WHERE ttl_days IS NOT NULL"
            ) as cur:
                rows = await cur.fetchall()
            now = datetime.now(UTC)
            for row in rows:
                age = now - datetime.fromisoformat(row["fetched_at"])
                if age > timedelta(days=row["ttl_days"]):
                    await db.execute(
                        "DELETE FROM records WHERE cache_key = ?", (row["cache_key"],)
                    )
                    deleted += 1
            await db.commit()
        return deleted

    async def invalidate(self, cache_key: str) -> bool:
        async with aiosqlite.connect(self.db_path) as db:
            cur = await db.execute(
                "DELETE FROM records WHERE cache_key = ?", (cache_key,)
            )
            await db.commit()
            return cur.rowcount > 0
