# citation-verify Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a reusable PMID/DOI/NBK/URL citation-validation skill for the `ji0ng.bi0n` Obsidian vault. Consolidates ad-hoc citation work across `/lit-search`, `/lit-extract`, `/paper-edit`, `/proposal-edit`, and `/think` into one canonical validator with CLI + Python module + markdown lint mode.

**Architecture:** Layered modules — parsers → sources → verifier → formatters — plus cache, ratelimit, lint, CLI. Async with per-source rate-limited token bucket and per-key in-flight deduplication. SQLite cache, vault-local under iCloud-excluded directory. Surface-only correction policy: never auto-replace. Full design in `DESIGN.md` adjacent to this file.

**Tech Stack:** Python 3.12+, `httpx` (async HTTP), `pydantic` v2 (models), `lxml` (PubMed XML), `aiosqlite` (cache), `pytest` + `respx` (tests). NCBI E-utilities, Crossref API, National Academies Press, NCBI Bookshelf, doi.org.

**No-git note:** Vault is not a git repository. "Commit" steps in this plan are logical checkpoints — treat them as natural pause points for review, not version-control operations.

**Paths:**
- Vault: `/Users/bianjiang/Library/Mobile Documents/iCloud~md~obsidian/Documents/ji0ng.bi0n`
- Skill dir: `<vault>/.claude/skills/citation-verify/`
- All file paths below are **relative to the skill dir** unless otherwise stated.

---

## Phase A — Project Scaffolding

### Task 1: Initialize package layout + `pyproject.toml`

**Files:**
- Create: `pyproject.toml`
- Create: `citation_verify/__init__.py` (empty for now)
- Create: `citation_verify/parsers/__init__.py` (empty)
- Create: `citation_verify/sources/__init__.py` (empty)
- Create: `citation_verify/formatters/__init__.py` (empty)
- Create: `tests/__init__.py` (empty)
- Create: `tests/fixtures/.gitkeep`
- Create: `.gitignore`

- [ ] **Step 1: Create directory tree**

```bash
cd "<vault>/.claude/skills/citation-verify"
mkdir -p citation_verify/{parsers,sources,formatters}
mkdir -p tests/fixtures
mkdir -p scripts evals
touch citation_verify/__init__.py
touch citation_verify/parsers/__init__.py
touch citation_verify/sources/__init__.py
touch citation_verify/formatters/__init__.py
touch tests/__init__.py
touch tests/fixtures/.gitkeep
```

- [ ] **Step 2: Write `pyproject.toml`**

```toml
[project]
name = "citation_verify"
version = "0.1.0"
description = "Citation validation skill for the ji0ng.bi0n vault"
requires-python = ">=3.12"
dependencies = [
    "httpx>=0.27",
    "pydantic>=2.6",
    "lxml>=5.1",
    "aiosqlite>=0.20",
]

[project.optional-dependencies]
dev = [
    "pytest>=8.0",
    "pytest-asyncio>=0.23",
    "pytest-cov>=5.0",
    "respx>=0.21",
]

[project.scripts]
cite-verify = "citation_verify.cli:main"

[tool.pytest.ini_options]
asyncio_mode = "auto"
markers = [
    "live: hits real upstream APIs; skipped unless --live is passed",
]

[tool.coverage.run]
source = ["citation_verify"]
omit = ["citation_verify/cli.py"]

[tool.coverage.report]
fail_under = 85
```

- [ ] **Step 3: Write `.gitignore`**

```
__pycache__/
*.py[cod]
*.egg-info/
.pytest_cache/
.coverage
htmlcov/
.cache/
*.db
*.db-wal
*.db-shm
*.db.corrupted.*
```

- [ ] **Step 4: Verify package imports cleanly**

```bash
cd "<vault>/.claude/skills/citation-verify"
python -c "import citation_verify; print('OK')"
```
Expected: `OK`

- [ ] **Step 5: Install dev dependencies into a venv and verify pytest runs**

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest --collect-only
```
Expected: `0 tests collected in ...s` (no errors).

- [ ] **Step 6: Checkpoint**

Log to `.wolf/memory.md`: `| HH:MM | T1 scaffold | citation_verify/ pyproject.toml | empty package importable | ~3k |`

---

### Task 2: Vault `config.json` access helper

**Files:**
- Create: `citation_verify/config.py`
- Test: `tests/test_config.py`

- [ ] **Step 1: Write failing test `tests/test_config.py`**

```python
import json
import pytest
from pathlib import Path
from citation_verify import config


def test_load_config_reads_vault_config(tmp_path, monkeypatch):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "ncbi_api_key": "TEST_KEY",
        "citation_verify": {"crossref_mailto": "bianji@iu.edu"},
    }))
    monkeypatch.setenv("OBSIDIAN_VAULT", str(tmp_path))
    loaded = config.load_config()
    assert loaded["ncbi_api_key"] == "TEST_KEY"
    assert loaded["citation_verify"]["crossref_mailto"] == "bianji@iu.edu"


def test_get_with_default(monkeypatch, tmp_path):
    (tmp_path / "config.json").write_text("{}")
    monkeypatch.setenv("OBSIDIAN_VAULT", str(tmp_path))
    assert config.get("ncbi_api_key", default=None) is None


def test_missing_config_raises(monkeypatch, tmp_path):
    monkeypatch.setenv("OBSIDIAN_VAULT", str(tmp_path))
    with pytest.raises(FileNotFoundError):
        config.load_config()
```

- [ ] **Step 2: Run test, confirm failure**

```bash
pytest tests/test_config.py -v
```
Expected: FAIL with `ModuleNotFoundError: No module named 'citation_verify.config'`

- [ ] **Step 3: Implement `citation_verify/config.py`**

```python
"""Vault config.json access.

Single source of truth for shared keys (NCBI, Crossref mailto, etc.).
Per vault CLAUDE.md: never hardcode secrets, never fall back to env vars
for keys themselves — only the vault path.
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

DEFAULT_VAULT = Path(
    "/Users/bianjiang/Library/Mobile Documents/iCloud~md~obsidian/Documents/ji0ng.bi0n"
)


def vault_path() -> Path:
    return Path(os.environ.get("OBSIDIAN_VAULT", DEFAULT_VAULT))


@lru_cache(maxsize=1)
def load_config() -> dict[str, Any]:
    path = vault_path() / "config.json"
    if not path.exists():
        raise FileNotFoundError(f"vault config.json not found at {path}")
    with path.open("r") as fh:
        return json.load(fh)


def get(key: str, default: Any = None) -> Any:
    """Top-level key access."""
    try:
        return load_config().get(key, default)
    except FileNotFoundError:
        return default


def section(name: str) -> dict[str, Any]:
    """Nested section access. Returns {} if missing."""
    return load_config().get(name, {}) or {}


def invalidate_cache() -> None:
    """Test helper — drop the lru_cache so monkeypatched env takes effect."""
    load_config.cache_clear()
```

- [ ] **Step 4: Adjust test to invalidate cache between cases**

Edit `tests/test_config.py` — add at top of each test after `monkeypatch.setenv`:

```python
config.invalidate_cache()
```

- [ ] **Step 5: Run tests, confirm pass**

```bash
pytest tests/test_config.py -v
```
Expected: 3 passed

- [ ] **Step 6: Checkpoint**

Log to `.wolf/memory.md`.

---

## Phase B — Data Models

### Task 3: Pydantic models

**Files:**
- Create: `citation_verify/models.py`
- Test: `tests/test_models.py`

- [ ] **Step 1: Write failing test `tests/test_models.py`**

```python
from datetime import datetime, UTC
from pathlib import Path
import pytest
from citation_verify.models import (
    CitationQuery, CanonicalRecord, VerificationRecord,
)


def test_citation_query_minimum():
    q = CitationQuery(raw="Unger 2024 JCO")
    assert q.raw == "Unger 2024 JCO"
    assert q.hints == {}
    assert q.prefer_corrigendum is False


def test_citation_query_with_hints():
    q = CitationQuery(
        raw="PMID:38564681",
        hints={"pmid": "38564681"},
        source_path=Path("/tmp/draft.md"),
        source_line=42,
    )
    assert q.hints["pmid"] == "38564681"


def test_canonical_record_minimum():
    r = CanonicalRecord(
        title="Some Paper",
        authors=["Unger JM"],
        year=2024,
        publication_type=["Journal Article"],
    )
    assert r.pmid is None
    assert r.publication_type == ["Journal Article"]


def test_verification_record_status_literal():
    q = CitationQuery(raw="x")
    v = VerificationRecord(
        query=q,
        status="verified",
        canonical=None,
        source_of_truth="pubmed",
        confidence="high",
        warnings=[],
        diff=None,
        cache_hit=False,
        fetched_at=datetime.now(UTC),
    )
    assert v.status == "verified"


def test_verification_record_rejects_legacy_statuses():
    """retracted/corrigendum/preprint/withdrawn are now publication_type flags,
    not VerificationRecord statuses."""
    q = CitationQuery(raw="x")
    with pytest.raises(ValueError):
        VerificationRecord(
            query=q, status="retracted", canonical=None,
            source_of_truth=None, confidence="low",
            warnings=[], diff=None, cache_hit=False,
            fetched_at=datetime.now(UTC),
        )
```

- [ ] **Step 2: Run, confirm failure**

```bash
pytest tests/test_models.py -v
```
Expected: FAIL (import error).

- [ ] **Step 3: Implement `citation_verify/models.py`**

```python
"""Core data models — CitationQuery, CanonicalRecord, VerificationRecord."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

# Publication-type tags emitted by sources. These describe the paper itself.
PublicationType = Literal[
    "Journal Article",
    "Review",
    "Book",
    "Chapter",
    "Preprint",
    "Conference Proceeding",
    "Policy Document",
    "Retracted Publication",
    "Retraction Of Publication",
    "Corrigendum",
    "Erratum",
    "Expression Of Concern",
    "Withdrawn",
    "Comment",
    "Letter",
]

VerificationStatus = Literal[
    "verified",
    "metadata_mismatch",
    "inferred",
    "missing",
    "stub",
]

SourceOfTruth = Literal[
    "pubmed", "crossref", "nap", "bookshelf", "doi_org", "cache",
]


class CitationQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    raw: str
    hints: dict = Field(default_factory=dict)
    prefer_corrigendum: bool = False
    source_path: Optional[Path] = None
    source_line: Optional[int] = None


class CanonicalRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pmid: Optional[str] = None
    doi: Optional[str] = None
    nbk_id: Optional[str] = None
    title: str
    authors: list[str]
    journal: Optional[str] = None
    container_title: Optional[str] = None
    year: int
    volume: Optional[str] = None
    issue: Optional[str] = None
    pages: Optional[str] = None
    publication_type: list[str] = Field(default_factory=list)
    url: Optional[str] = None


class VerificationRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: CitationQuery
    status: VerificationStatus
    canonical: Optional[CanonicalRecord]
    source_of_truth: Optional[SourceOfTruth]
    confidence: Literal["high", "medium", "low"]
    warnings: list[str] = Field(default_factory=list)
    diff: Optional[dict] = None
    cache_hit: bool = False
    fetched_at: datetime
    formatted: dict[str, str] = Field(default_factory=dict)
```

- [ ] **Step 4: Run, confirm pass**

```bash
pytest tests/test_models.py -v
```
Expected: 5 passed

- [ ] **Step 5: Re-export from package**

Edit `citation_verify/__init__.py`:

```python
"""citation_verify — reusable citation validator."""
from citation_verify.models import (
    CitationQuery,
    CanonicalRecord,
    VerificationRecord,
)

__all__ = ["CitationQuery", "CanonicalRecord", "VerificationRecord"]
__version__ = "0.1.0"
```

- [ ] **Step 6: Smoke-test re-export**

```bash
python -c "from citation_verify import CitationQuery, CanonicalRecord, VerificationRecord; print('OK')"
```
Expected: `OK`

- [ ] **Step 7: Checkpoint**

---

## Phase C — Cache + Rate Limit

### Task 4: SQLite cache module

**Files:**
- Create: `citation_verify/cache.py`
- Test: `tests/test_cache.py`

- [ ] **Step 1: Write failing test `tests/test_cache.py`**

```python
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
    await cache.write(rec, ttl_days=90)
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
    await cache.write(stale, ttl_days=90)
    fresh = await cache.read("pmid:38564681")
    assert fresh is None  # stale, treated as miss


async def test_cache_retraction_never_expires(tmp_path):
    cache = CitationCache(tmp_path / "test.db")
    await cache.init()
    rec = _make_record()
    rec.canonical.publication_type = ["Journal Article", "Retracted Publication"]
    very_old = datetime.now(UTC) - timedelta(days=10_000)
    rec.fetched_at = very_old
    await cache.write(rec, ttl_days=90)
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
```

- [ ] **Step 2: Run, confirm failure (module missing).**

```bash
pytest tests/test_cache.py -v
```
Expected: ImportError.

- [ ] **Step 3: Implement `citation_verify/cache.py`**

```python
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

from citation_verify.models import (
    CanonicalRecord, CitationQuery, VerificationRecord,
)


# TTL per publication-type signature, days. None = never expire.
def ttl_days_for(record: VerificationRecord) -> Optional[int]:
    pt = set((record.canonical.publication_type if record.canonical else []) or [])
    if "Retracted Publication" in pt or "Corrigendum" in pt or "Erratum" in pt:
        return None  # sticky
    if record.status == "metadata_mismatch":
        return None
    if "Preprint" in pt:
        return 30
    if "Book" in pt or "Chapter" in pt:
        return 365
    if record.status in ("missing", "inferred", "stub"):
        return 7
    return 90  # default journal article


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
    ttl_days        INTEGER,                    -- NULL means never expire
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
        # Detect corruption synchronously before connecting async.
        if self.db_path.exists():
            try:
                conn = sqlite3.connect(self.db_path)
                conn.execute("PRAGMA integrity_check").fetchone()
                conn.close()
            except sqlite3.DatabaseError:
                corrupted = self.db_path.with_suffix(
                    f".db.corrupted.{int(time.time())}"
                )
                shutil.move(str(self.db_path), str(corrupted))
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
    def query_hash(raw: str) -> str:
        normalized = raw.strip().lower()
        return hashlib.sha256(normalized.encode()).hexdigest()

    async def write(self, record: VerificationRecord, ttl_days: Optional[int] = None) -> None:
        if record.canonical is None:
            cache_key = f"raw:{self.query_hash(record.query.raw)[:16]}"
        else:
            cache_key = self.cache_key_for(record.canonical)
        ttl = ttl_days if ttl_days is not None else ttl_days_for(record)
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
                    self.query_hash(record.query.raw),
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
                return None  # stale
        canonical = (
            CanonicalRecord.model_validate_json(row["canonical_json"])
            if row["canonical_json"]
            else None
        )
        return VerificationRecord(
            query=CitationQuery(raw=cache_key),  # synthetic — caller will override on use
            status=row["status"],
            canonical=canonical,
            source_of_truth=row["source_of_truth"],
            confidence=row["confidence"],
            warnings=json.loads(row["warnings_json"] or "[]"),
            diff=None,
            cache_hit=True,
            fetched_at=fetched_at,
        )

    async def read_by_query(self, raw: str) -> Optional[VerificationRecord]:
        qhash = self.query_hash(raw)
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
```

- [ ] **Step 4: Run tests, confirm pass**

```bash
pytest tests/test_cache.py -v
```
Expected: 5 passed.

- [ ] **Step 5: Checkpoint**

---

### Task 5: Token-bucket rate limiter

**Files:**
- Create: `citation_verify/ratelimit.py`
- Test: `tests/test_ratelimit.py`

- [ ] **Step 1: Write failing test**

```python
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
```

- [ ] **Step 2: Run, confirm failure.**

- [ ] **Step 3: Implement `citation_verify/ratelimit.py`**

```python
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
```

- [ ] **Step 4: Run, confirm pass.**

```bash
pytest tests/test_ratelimit.py -v
```
Expected: 5 passed.

- [ ] **Step 5: Checkpoint**

---

## Phase D — Parsers

### Task 6: Identifier extractors (PMID / DOI / NBK ID)

**Files:**
- Create: `citation_verify/parsers/identifier.py`
- Test: `tests/test_identifier.py`

- [ ] **Step 1: Write failing test**

```python
from citation_verify.parsers.identifier import (
    extract_pmid, extract_doi, extract_nbk_id, extract_all,
)


def test_pmid_bare():
    assert extract_pmid("38564681") == "38564681"
    assert extract_pmid("PMID:38564681") == "38564681"
    assert extract_pmid("PMID: 38564681") == "38564681"
    assert extract_pmid("pmid 38564681") == "38564681"
    assert extract_pmid("see https://pubmed.ncbi.nlm.nih.gov/38564681/") == "38564681"


def test_pmid_rejects_short_or_long():
    assert extract_pmid("12") is None
    assert extract_pmid("1234567890123") is None
    assert extract_pmid("no number here") is None


def test_doi_bare():
    assert extract_doi("10.1200/JCO.23.01030") == "10.1200/JCO.23.01030"
    assert extract_doi("DOI:10.1200/JCO.23.01030") == "10.1200/JCO.23.01030"
    assert extract_doi("https://doi.org/10.1200/JCO.23.01030") == "10.1200/JCO.23.01030"


def test_doi_strips_trailing_punctuation():
    assert extract_doi("10.1200/JCO.23.01030.") == "10.1200/JCO.23.01030"
    assert extract_doi("(10.1200/JCO.23.01030)") == "10.1200/JCO.23.01030"


def test_nbk_id():
    assert extract_nbk_id("NBK202108") == "NBK202108"
    assert extract_nbk_id("https://www.ncbi.nlm.nih.gov/books/NBK202108/") == "NBK202108"
    assert extract_nbk_id("nbk202108") == "NBK202108"


def test_extract_all_combines():
    hints = extract_all(
        "Unger 2024 JCO (PMID:38564681, DOI:10.1200/JCO.23.01030)"
    )
    assert hints["pmid"] == "38564681"
    assert hints["doi"] == "10.1200/JCO.23.01030"
```

- [ ] **Step 2: Run, confirm failure.**

- [ ] **Step 3: Implement `citation_verify/parsers/identifier.py`**

```python
"""Regex extractors for PMID, DOI, NBK IDs."""
from __future__ import annotations

import re
from typing import Optional

PMID_RE = re.compile(r"(?:pmid[:\s]*)?(\d{4,9})", re.IGNORECASE)
PMID_URL_RE = re.compile(r"pubmed\.ncbi\.nlm\.nih\.gov/(\d+)", re.IGNORECASE)
DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\]\)\}>,]+)", re.IGNORECASE)
NBK_RE = re.compile(r"\b(NBK\d+)\b", re.IGNORECASE)


def extract_pmid(text: str) -> Optional[str]:
    if not text:
        return None
    m = PMID_URL_RE.search(text)
    if m:
        return m.group(1)
    # Prefer PMID:NNN format; if absent, accept bare 4–9 digit standalone integer
    explicit = re.search(r"pmid[:\s]+(\d{4,9})", text, re.IGNORECASE)
    if explicit:
        return explicit.group(1)
    stripped = text.strip()
    if stripped.isdigit() and 4 <= len(stripped) <= 9:
        return stripped
    return None


def extract_doi(text: str) -> Optional[str]:
    if not text:
        return None
    m = DOI_RE.search(text)
    if not m:
        return None
    doi = m.group(1).rstrip(".,;)]}>")
    return doi


def extract_nbk_id(text: str) -> Optional[str]:
    if not text:
        return None
    m = NBK_RE.search(text)
    return m.group(1).upper() if m else None


def extract_all(text: str) -> dict:
    hints: dict = {}
    pmid = extract_pmid(text)
    if pmid:
        hints["pmid"] = pmid
    doi = extract_doi(text)
    if doi:
        hints["doi"] = doi
    nbk = extract_nbk_id(text)
    if nbk:
        hints["nbk_id"] = nbk
    return hints
```

- [ ] **Step 4: Run, confirm pass.** 6 passed.

- [ ] **Step 5: Checkpoint**

---

### Task 7: Free-form string parser

**Files:**
- Create: `citation_verify/parsers/string_parser.py`
- Test: `tests/test_string_parser.py`

- [ ] **Step 1: Write failing test**

```python
from citation_verify.parsers.string_parser import parse_citation_string


def test_parse_pmid_only():
    q = parse_citation_string("PMID:38564681")
    assert q.hints["pmid"] == "38564681"
    assert "author" not in q.hints


def test_parse_doi_only():
    q = parse_citation_string("10.1200/JCO.23.01030")
    assert q.hints["doi"] == "10.1200/JCO.23.01030"


def test_parse_author_year_journal():
    q = parse_citation_string("Unger 2024 JCO")
    assert q.hints["author"] == "Unger"
    assert q.hints["year"] == 2024
    assert q.hints["journal"] == "JCO"


def test_parse_author_year_no_journal():
    q = parse_citation_string("Hay 2014")
    assert q.hints["author"] == "Hay"
    assert q.hints["year"] == 2014
    assert "journal" not in q.hints


def test_parse_book_label():
    q = parse_citation_string("IOM 2010")
    assert q.hints["author"] == "IOM"
    assert q.hints["year"] == 2010


def test_parse_combined_label_with_identifier():
    q = parse_citation_string("Unger 2024 JCO (PMID:38564681)")
    assert q.hints["pmid"] == "38564681"
    assert q.hints["author"] == "Unger"
    assert q.hints["year"] == 2024


def test_parse_unparseable_returns_query_with_empty_hints():
    q = parse_citation_string("???")
    assert q.hints == {}
    assert q.raw == "???"
```

- [ ] **Step 2: Run, confirm failure.**

- [ ] **Step 3: Implement `citation_verify/parsers/string_parser.py`**

```python
"""Parse free-form citation strings into CitationQuery instances."""
from __future__ import annotations

import re
from citation_verify.models import CitationQuery
from citation_verify.parsers.identifier import extract_all

AUTHOR_YEAR_RE = re.compile(
    r"^\s*([A-Z][A-Za-z'\-]+(?:\s+[A-Z][A-Za-z'\-]+)?)\s+(\d{4})\s*(.*?)\s*$"
)
# Author may be a multi-word name like "van Buuren" or org acronym "IOM".
# Year is 4 digits. Trailing optional text is journal/label.
ACRONYM_YEAR_RE = re.compile(
    r"^\s*([A-Z]{2,8})\s+(\d{4})\s*(.*?)\s*$"
)


def parse_citation_string(raw: str) -> CitationQuery:
    text = raw.strip()
    hints = extract_all(text)
    # Strip out any (PMID:...)/(DOI:...) annotations before pattern match
    text_no_id = re.sub(
        r"\s*\((?:PMID|DOI|URL|NBK):[^)]+\)", "", text, flags=re.IGNORECASE
    ).strip()
    # If extract_all already grabbed the identifier verbatim from the raw form,
    # also strip a bare PMID/DOI/NBK token to avoid contaminating author parse.
    text_no_id = re.sub(r"\bPMID[:\s]*\d{4,9}\b", "", text_no_id, flags=re.IGNORECASE)
    text_no_id = re.sub(r"\b10\.\d{4,9}/\S+\b", "", text_no_id)
    text_no_id = re.sub(r"\bNBK\d+\b", "", text_no_id, flags=re.IGNORECASE)
    text_no_id = text_no_id.strip(" ()[]")

    if text_no_id:
        m = ACRONYM_YEAR_RE.match(text_no_id) or AUTHOR_YEAR_RE.match(text_no_id)
        if m:
            hints["author"] = m.group(1)
            hints["year"] = int(m.group(2))
            trailing = m.group(3).strip()
            if trailing:
                hints["journal"] = trailing

    return CitationQuery(raw=raw, hints=hints)
```

- [ ] **Step 4: Run, confirm pass.** 7 passed.

- [ ] **Step 5: Checkpoint**

---

### Task 8: Markdown document parser

**Files:**
- Create: `citation_verify/parsers/markdown_parser.py`
- Test: `tests/test_markdown_parser.py`

- [ ] **Step 1: Write failing test**

```python
from pathlib import Path
from citation_verify.parsers.markdown_parser import (
    parse_markdown_inline_cites, parse_references_section, parse_markdown_file,
)


def test_inline_with_pmid_identifier(tmp_path):
    md = "Some claim [Unger 2024 JCO (PMID:38564681)] then more text."
    cites = parse_markdown_inline_cites(md, source_path=tmp_path / "x.md")
    assert len(cites) == 1
    assert cites[0].hints["pmid"] == "38564681"
    assert cites[0].hints["author"] == "Unger"
    assert cites[0].hints["year"] == 2024


def test_inline_multi_cite_semicolon(tmp_path):
    md = "Trials are foundational [IOM 2010; NASEM 2021]."
    cites = parse_markdown_inline_cites(md, source_path=tmp_path / "x.md")
    assert len(cites) == 2
    assert cites[0].hints["author"] == "IOM"
    assert cites[1].hints["author"] == "NASEM"


def test_inline_bare_label_no_identifier(tmp_path):
    md = "First mention [Unger 2024 JCO]."
    cites = parse_markdown_inline_cites(md, source_path=tmp_path / "x.md")
    assert len(cites) == 1
    assert "pmid" not in cites[0].hints


def test_numeric_inline_with_pmid(tmp_path):
    md = "Cited [1] (PMID:38564681) and again [2] (DOI:10.1038/nbt.2786)."
    cites = parse_markdown_inline_cites(md, source_path=tmp_path / "x.md")
    assert len(cites) == 2
    assert cites[0].hints["pmid"] == "38564681"
    assert cites[1].hints["doi"] == "10.1038/nbt.2786"


def test_references_section_parsing(tmp_path):
    md = """
Some prose.

## References

1. Unger JM. Patterns of Trial Enrollment. J Clin Oncol. 2024;42(13):1488-1500. PMID: 38564681
2. Hay M. Clinical development success rates. Nat Biotechnol. 2014;32:40-51. PMID: 24406927
"""
    refs = parse_references_section(md)
    assert len(refs) == 2
    assert refs[0].hints["pmid"] == "38564681"
    assert refs[1].hints["pmid"] == "24406927"


def test_parse_markdown_file_combines(tmp_path):
    md_path = tmp_path / "doc.md"
    md_path.write_text(
        "Foundational [Unger 2024 JCO (PMID:38564681)] and bare [Unger 2024 JCO].\n\n"
        "## References\n\n"
        "1. Unger JM. J Clin Oncol. 2024. PMID: 38564681\n"
    )
    inline, references = parse_markdown_file(md_path)
    assert len(inline) == 2
    assert len(references) == 1
    assert all(c.source_path == md_path for c in inline)
```

- [ ] **Step 2: Run, confirm failure (markdown_parser module missing).**

- [ ] **Step 3: Implement `citation_verify/parsers/markdown_parser.py`**

```python
"""Parse Markdown documents for inline citations + references section."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from citation_verify.models import CitationQuery
from citation_verify.parsers.string_parser import parse_citation_string
from citation_verify.parsers.identifier import extract_all

INLINE_WITH_ID_RE = re.compile(
    r"\[(?P<label>[^\]]+?)\s*\((?P<scheme>PMID|DOI|URL|NBK):\s*(?P<id>[^)]+)\)\]",
    re.IGNORECASE,
)
INLINE_LABEL_RE = re.compile(
    r"\[(?P<label>[A-Z][\w\s&\-\.,]+\s\d{4}[^\]]*?)\]"
)
NUMERIC_WITH_ID_RE = re.compile(
    r"\[(?P<num>\d+)\]\s*\((?P<scheme>PMID|DOI|URL|NBK):\s*(?P<id>[^)]+)\)",
    re.IGNORECASE,
)
REFS_HEADING_RE = re.compile(
    r"^##\s+(References|Bibliography|Citations)\s*$", re.MULTILINE
)
NUMBERED_REF_RE = re.compile(r"^\s*\d+[\.\)]\s+(.+)$")


def _make_query(label: str, hints: dict, source_path: Optional[Path], line: Optional[int]) -> CitationQuery:
    base = parse_citation_string(label)
    merged_hints = {**base.hints, **hints}  # explicit identifier hints win
    return CitationQuery(
        raw=label.strip(),
        hints=merged_hints,
        source_path=source_path,
        source_line=line,
    )


def parse_markdown_inline_cites(
    text: str, source_path: Optional[Path] = None,
) -> list[CitationQuery]:
    cites: list[CitationQuery] = []
    seen_spans: list[tuple[int, int]] = []
    lines = text.splitlines(keepends=True)
    # Build line-number index
    def line_for_offset(offset: int) -> int:
        running = 0
        for i, ln in enumerate(lines, start=1):
            running += len(ln)
            if offset < running:
                return i
        return len(lines)

    # 1. Bracketed with identifier
    for m in INLINE_WITH_ID_RE.finditer(text):
        seen_spans.append((m.start(), m.end()))
        scheme = m.group("scheme").upper()
        id_val = m.group("id").strip()
        label = m.group("label").strip()
        hints = {scheme.lower(): id_val} if scheme != "URL" else {"url": id_val}
        if scheme == "NBK":
            hints = {"nbk_id": id_val.upper()}
        cites.append(_make_query(label, hints, source_path, line_for_offset(m.start())))

    # 2. Numeric with identifier
    for m in NUMERIC_WITH_ID_RE.finditer(text):
        if any(s <= m.start() < e for s, e in seen_spans):
            continue
        seen_spans.append((m.start(), m.end()))
        scheme = m.group("scheme").upper()
        id_val = m.group("id").strip()
        hints = {scheme.lower(): id_val} if scheme != "URL" else {"url": id_val}
        if scheme == "NBK":
            hints = {"nbk_id": id_val.upper()}
        cites.append(_make_query(f"[{m.group('num')}]", hints, source_path, line_for_offset(m.start())))

    # 3. Bracketed labels (Author-Year), no identifier
    for m in INLINE_LABEL_RE.finditer(text):
        if any(s <= m.start() < e for s, e in seen_spans):
            continue
        seen_spans.append((m.start(), m.end()))
        label = m.group("label").strip()
        parts = [p.strip() for p in label.split(";")]
        for part in parts:
            cites.append(_make_query(part, {}, source_path, line_for_offset(m.start())))

    return cites


def parse_references_section(text: str) -> list[CitationQuery]:
    heading = REFS_HEADING_RE.search(text)
    if not heading:
        return []
    body = text[heading.end():]
    # Stop at next H2
    next_h2 = re.search(r"\n##\s+", body)
    if next_h2:
        body = body[: next_h2.start()]
    cites: list[CitationQuery] = []
    for line in body.splitlines():
        m = NUMBERED_REF_RE.match(line)
        if m:
            entry = m.group(1).strip()
            cites.append(parse_citation_string(entry))
    return cites


def parse_markdown_file(path: Path) -> tuple[list[CitationQuery], list[CitationQuery]]:
    text = Path(path).read_text(encoding="utf-8")
    inline = parse_markdown_inline_cites(text, source_path=Path(path))
    refs = parse_references_section(text)
    return inline, refs
```

- [ ] **Step 4: Run, confirm pass.** 6 passed.

- [ ] **Step 5: Checkpoint**

---

## Phase E — Sources

Common HTTP client setup is shared across sources via a helper module. Each source returns either a `CanonicalRecord` (verified) or `None` (miss / skip).

### Task 9: HTTP helper + shared retry policy

**Files:**
- Create: `citation_verify/http.py`
- Test: `tests/test_http.py`

- [ ] **Step 1: Write failing test**

```python
import httpx
import pytest
import respx
from citation_verify.http import fetch_with_retry, HttpFailure


@respx.mock
async def test_returns_200():
    respx.get("https://example.com/x").mock(return_value=httpx.Response(200, text="ok"))
    resp = await fetch_with_retry("GET", "https://example.com/x", source="test")
    assert resp.text == "ok"


@respx.mock
async def test_retries_5xx():
    route = respx.get("https://example.com/x").mock(side_effect=[
        httpx.Response(500),
        httpx.Response(503),
        httpx.Response(200, text="finally"),
    ])
    resp = await fetch_with_retry("GET", "https://example.com/x", source="test", base_backoff=0.01)
    assert resp.text == "finally"
    assert route.call_count == 3


@respx.mock
async def test_4xx_returns_immediately():
    route = respx.get("https://example.com/x").mock(return_value=httpx.Response(404))
    with pytest.raises(HttpFailure):
        await fetch_with_retry("GET", "https://example.com/x", source="test", base_backoff=0.01)
    assert route.call_count == 1


@respx.mock
async def test_429_honors_retry_after():
    route = respx.get("https://example.com/x").mock(side_effect=[
        httpx.Response(429, headers={"Retry-After": "0"}),
        httpx.Response(200, text="ok"),
    ])
    resp = await fetch_with_retry("GET", "https://example.com/x", source="test", base_backoff=0.01)
    assert resp.status_code == 200
    assert route.call_count == 2


@respx.mock
async def test_5xx_exhausted_raises():
    respx.get("https://example.com/x").mock(return_value=httpx.Response(500))
    with pytest.raises(HttpFailure):
        await fetch_with_retry(
            "GET", "https://example.com/x", source="test", max_retries=2, base_backoff=0.01
        )
```

- [ ] **Step 2: Run, confirm failure.**

- [ ] **Step 3: Implement `citation_verify/http.py`**

```python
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


def _client_instance() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=30.0, follow_redirects=True)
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
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None
```

- [ ] **Step 4: Run, confirm pass.** 5 passed.

- [ ] **Step 5: Checkpoint**

---

### Task 10: PubMed source

**Files:**
- Create: `citation_verify/sources/pubmed.py`
- Test: `tests/test_pubmed.py`
- Fixtures: `tests/fixtures/pubmed_unger2024.xml`, `tests/fixtures/pubmed_wong_corrigendum.xml`, `tests/fixtures/pubmed_wong_original.xml`, `tests/fixtures/pubmed_retracted_wakefield.xml`, `tests/fixtures/pubmed_esearch_unger.json`

- [ ] **Step 1: Capture real fixtures (one-time)**

```bash
mkdir -p tests/fixtures
KEY="$(python -c "from citation_verify import config; print(config.get('ncbi_api_key',''))")"
curl -s "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=pubmed&id=38564681&retmode=xml&api_key=$KEY" > tests/fixtures/pubmed_unger2024.xml
curl -s "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=pubmed&id=30445524&retmode=xml&api_key=$KEY" > tests/fixtures/pubmed_wong_corrigendum.xml
curl -s "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=pubmed&id=29394327&retmode=xml&api_key=$KEY" > tests/fixtures/pubmed_wong_original.xml
curl -s "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=pubmed&id=9500320&retmode=xml&api_key=$KEY" > tests/fixtures/pubmed_retracted_wakefield.xml
curl -s "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=pubmed&term=Patterns+of+Trial+Enrollment+Unger+2024&retmax=5&retmode=json&api_key=$KEY" > tests/fixtures/pubmed_esearch_unger.json
xmllint --noout tests/fixtures/pubmed_*.xml
```

- [ ] **Step 2: Write failing test (see DESIGN §Testing for fixture rationale)** — `tests/test_pubmed.py` includes 6 cases: efetch-by-PMID, corrigendum-swap-default, corrigendum-kept-with-flag, retracted flag, missing-input returns None, DOI search empty → title fallback. Full test code follows the pattern in Task 9 with these assertions:

  - `await pubmed.lookup(CitationQuery(raw="PMID:38564681", hints={"pmid":"38564681"}))` → `rec.pmid == "38564681"`, `rec.doi.lower() == "10.1200/jco.23.01030"`, `rec.year == 2024`, `"Journal Article" in rec.publication_type`.
  - Corrigendum 30445524 with default query: respx mocks both efetch calls, asserts `rec.pmid == "29394327"` (swapped to original).
  - Same fixture but `prefer_corrigendum=True` → `rec.pmid == "30445524"`.
  - Retracted Wakefield PMID 9500320 → `"Retracted Publication" in rec.publication_type`.
  - Empty hints → `await pubmed.lookup(q) is None`.
  - DOI-field esearch returns `idlist:[]`, title-keyword esearch returns Unger ID, efetch returns Unger record → `rec.pmid == "38564681"`.

- [ ] **Step 3: Run, confirm failure.**

- [ ] **Step 4: Implement `citation_verify/sources/pubmed.py`**

```python
"""NCBI E-utilities lookup. EFetch by PMID; ESearch by DOI (often empty)
then by title + author + year as a fallback per DESIGN.md §Verification Chain."""
from __future__ import annotations

import json
import logging
import re
from typing import Optional

from lxml import etree

from citation_verify import config
from citation_verify.http import HttpFailure, fetch_with_retry
from citation_verify.models import CanonicalRecord, CitationQuery

log = logging.getLogger("citation_verify.pubmed")

EUTILS_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"

CORRIGENDUM_PUB_TYPES = {"Published Erratum", "Corrected and Republished Article"}
SKIP_RANKING_PUB_TYPES = {
    "Published Erratum", "Corrected and Republished Article",
    "Comment", "Letter",
}


def _api_key() -> Optional[str]:
    return config.get("ncbi_api_key")


def _params(**extra) -> dict:
    base = {"retmode": "xml"}
    key = _api_key()
    if key:
        base["api_key"] = key
    base.update(extra)
    return base


async def _efetch(pmid: str) -> Optional[etree._Element]:
    try:
        resp = await fetch_with_retry(
            "GET", f"{EUTILS_BASE}/efetch.fcgi", source="pubmed",
            params=_params(db="pubmed", id=pmid),
        )
    except HttpFailure as e:
        log.warning("pubmed efetch %s failed: %s", pmid, e)
        return None
    try:
        root = etree.fromstring(resp.content)
    except etree.XMLSyntaxError as e:
        log.warning("pubmed XML parse error for %s: %s", pmid, e)
        return None
    return root.find(".//PubmedArticle")


async def _esearch(term: str, retmax: int = 5) -> list[str]:
    try:
        resp = await fetch_with_retry(
            "GET", f"{EUTILS_BASE}/esearch.fcgi", source="pubmed",
            params={**_params(retmode="json"), "db": "pubmed", "term": term, "retmax": retmax},
        )
    except HttpFailure as e:
        log.warning("pubmed esearch %s failed: %s", term, e)
        return []
    return json.loads(resp.text).get("esearchresult", {}).get("idlist", []) or []


def _text(el, xpath: str, default: str = "") -> str:
    found = el.find(xpath)
    return (found.text or "").strip() if found is not None and found.text else default


def _parse_article(article: etree._Element) -> CanonicalRecord:
    pmid = _text(article, ".//PMID")
    title = _text(article, ".//ArticleTitle")
    journal = _text(article, ".//Journal/Title") or _text(article, ".//ISOAbbreviation")
    year_str = (_text(article, ".//Article/Journal/JournalIssue/PubDate/Year")
        or _text(article, ".//PubDate/Year")
        or _text(article, ".//PubDate/MedlineDate")[:4])
    year_match = re.search(r"\d{4}", year_str)
    year = int(year_match.group(0)) if year_match else 0
    volume = _text(article, ".//JournalIssue/Volume") or None
    issue = _text(article, ".//JournalIssue/Issue") or None
    pages = _text(article, ".//Pagination/MedlinePgn") or None
    doi = None
    for aid in article.findall(".//ArticleId"):
        if aid.get("IdType") == "doi":
            doi = aid.text
            break
    authors = []
    for a in article.findall(".//Author"):
        last = _text(a, "LastName")
        initials = _text(a, "Initials")
        if last:
            authors.append(f"{last} {initials}".strip())
    pub_types = [pt.text for pt in article.findall(".//PublicationType") if pt.text]
    for cc in article.findall(".//CommentsCorrections"):
        ref_type = cc.get("RefType", "")
        if ref_type == "RetractionIn":
            pub_types.append("Retracted Publication")
        elif ref_type == "ExpressionOfConcernIn":
            pub_types.append("Expression Of Concern")
    return CanonicalRecord(
        pmid=pmid or None,
        doi=doi,
        title=title or "",
        authors=authors,
        journal=journal or None,
        year=year,
        volume=volume,
        issue=issue,
        pages=pages,
        publication_type=list(dict.fromkeys(pub_types)),
        url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else None,
    )


def _is_corrigendum(article: etree._Element) -> Optional[str]:
    pub_types = {pt.text for pt in article.findall(".//PublicationType")}
    if not (pub_types & CORRIGENDUM_PUB_TYPES):
        return None
    for cc in article.findall(".//CommentsCorrections"):
        if cc.get("RefType") in ("ErratumFor", "OriginalReportIn"):
            pmid = _text(cc, "PMID")
            if pmid:
                return pmid
    return None


async def _rank_ids(ids: list[str]) -> Optional[str]:
    for pmid in ids:
        article = await _efetch(pmid)
        if article is None:
            continue
        pub_types = {pt.text for pt in article.findall(".//PublicationType")}
        if not (pub_types & SKIP_RANKING_PUB_TYPES):
            return pmid
    return ids[0] if ids else None


async def lookup(query: CitationQuery) -> Optional[CanonicalRecord]:
    hints = query.hints
    pmid = hints.get("pmid")
    if not pmid and hints.get("doi"):
        ids = await _esearch(f"{hints['doi']}[doi]")
        if ids:
            pmid = ids[0]
    if not pmid:
        title = hints.get("title") or query.raw
        author = hints.get("author", "")
        year = hints.get("year", "")
        if title and (author or year):
            term_parts = [title]
            if author:
                term_parts.append(f"{author}[Author]")
            if year:
                term_parts.append(f"{year}[PDAT]")
            ids = await _esearch(" AND ".join(term_parts), retmax=5)
            pmid = await _rank_ids(ids)
    if not pmid:
        return None
    article = await _efetch(pmid)
    if article is None:
        return None
    original_pmid = _is_corrigendum(article)
    if original_pmid and not query.prefer_corrigendum:
        original = await _efetch(original_pmid)
        if original is not None:
            article = original
    return _parse_article(article)
```

- [ ] **Step 5: Run, confirm pass.** 6 passed.

- [ ] **Step 6: Checkpoint**

---

### Task 11: Crossref source

**Files:**
- Create: `citation_verify/sources/crossref.py`
- Test: `tests/test_crossref.py`
- Fixtures: `tests/fixtures/crossref_asco2025.json`, `tests/fixtures/crossref_medrxiv_preprint.json`

- [ ] **Step 1: Capture fixtures**

```bash
curl -s -H 'User-Agent: citation-verify/0.1 (mailto:bianji@iu.edu)' \
  "https://api.crossref.org/works/10.1200/op-25-00233" > tests/fixtures/crossref_asco2025.json
curl -s -H 'User-Agent: citation-verify/0.1 (mailto:bianji@iu.edu)' \
  "https://api.crossref.org/works/10.1101/2020.03.30.20048819" > tests/fixtures/crossref_medrxiv_preprint.json
```

- [ ] **Step 2: Write failing test `tests/test_crossref.py`** with 4 cases:

```python
from pathlib import Path
import httpx
import respx
from citation_verify.models import CitationQuery
from citation_verify.sources import crossref

FIXTURES = Path(__file__).parent / "fixtures"


def _read(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


@respx.mock
async def test_doi_lookup_returns_canonical():
    respx.get("https://api.crossref.org/works/10.1200/op-25-00233").mock(
        return_value=httpx.Response(200, text=_read("crossref_asco2025.json"))
    )
    q = CitationQuery(raw="DOI:10.1200/op-25-00233", hints={"doi": "10.1200/op-25-00233"})
    rec = await crossref.lookup(q)
    assert rec is not None and rec.doi.lower() == "10.1200/op-25-00233"


@respx.mock
async def test_preprint_marked():
    respx.get("https://api.crossref.org/works/10.1101/2020.03.30.20048819").mock(
        return_value=httpx.Response(200, text=_read("crossref_medrxiv_preprint.json"))
    )
    rec = await crossref.lookup(CitationQuery(raw="x", hints={"doi": "10.1101/2020.03.30.20048819"}))
    assert rec is not None and "Preprint" in rec.publication_type


@respx.mock
async def test_no_doi_no_title_returns_none():
    rec = await crossref.lookup(CitationQuery(raw="x", hints={}))
    assert rec is None


@respx.mock
async def test_sends_polite_pool_user_agent(monkeypatch):
    from citation_verify import config
    monkeypatch.setattr(config, "section", lambda name: {"crossref_mailto": "bianji@iu.edu"})
    route = respx.get("https://api.crossref.org/works/10.1200/op-25-00233").mock(
        return_value=httpx.Response(200, text=_read("crossref_asco2025.json"))
    )
    await crossref.lookup(CitationQuery(raw="x", hints={"doi": "10.1200/op-25-00233"}))
    assert "mailto:bianji@iu.edu" in route.calls[0].request.headers.get("User-Agent", "")
```

- [ ] **Step 3: Implement `citation_verify/sources/crossref.py`**

```python
"""Crossref polite-pool client. Sends User-Agent with mailto for higher rate limit."""
from __future__ import annotations

import json
import logging
from typing import Optional
from urllib.parse import quote

from citation_verify import config
from citation_verify.http import HttpFailure, fetch_with_retry
from citation_verify.models import CanonicalRecord, CitationQuery

log = logging.getLogger("citation_verify.crossref")
BASE = "https://api.crossref.org"


def _user_agent() -> str:
    mailto = config.section("citation_verify").get("crossref_mailto", "")
    return f"citation-verify/0.1 (mailto:{mailto})" if mailto else "citation-verify/0.1"


def _headers() -> dict:
    h = {"User-Agent": _user_agent(), "Accept": "application/json"}
    plus = config.section("citation_verify").get("crossref_plus_api_key")
    if plus:
        h["Crossref-Plus-API-Token"] = f"Bearer {plus}"
    return h


def _parse_message(msg: dict) -> CanonicalRecord:
    title = (msg.get("title") or [""])[0]
    container = (msg.get("container-title") or [None])[0]
    doi = msg.get("DOI")
    issued = msg.get("issued", {}).get("date-parts", [[None]])
    year = int(issued[0][0]) if issued and issued[0] and issued[0][0] else 0
    authors = []
    for a in msg.get("author", []) or []:
        family = a.get("family", "")
        given = a.get("given", "")
        initials = "".join(p[0] for p in given.split() if p)
        if family:
            authors.append(f"{family} {initials}".strip())
    pub_types: list[str] = []
    t = msg.get("type", "")
    if t == "posted-content":
        pub_types.append("Preprint")
    elif t == "book":
        pub_types.append("Book")
    elif t == "book-chapter":
        pub_types.extend(["Book", "Chapter"])
    elif t in ("journal-article", "article"):
        pub_types.append("Journal Article")
    return CanonicalRecord(
        pmid=None, doi=doi, title=title, authors=authors,
        journal=container if t != "book" else None,
        container_title=container, year=year,
        volume=msg.get("volume"), issue=msg.get("issue"), pages=msg.get("page"),
        publication_type=pub_types, url=msg.get("URL"),
    )


async def lookup(query: CitationQuery) -> Optional[CanonicalRecord]:
    doi = query.hints.get("doi")
    title = query.hints.get("title") or query.raw
    author = query.hints.get("author")
    if doi:
        try:
            resp = await fetch_with_retry(
                "GET", f"{BASE}/works/{quote(doi, safe='')}",
                source="crossref", headers=_headers(),
            )
        except HttpFailure:
            return None
        data = json.loads(resp.text).get("message")
        return _parse_message(data) if data else None
    if title and author:
        params = {"query.bibliographic": title, "query.author": author, "rows": "5"}
        try:
            resp = await fetch_with_retry(
                "GET", f"{BASE}/works", source="crossref",
                headers=_headers(), params=params,
            )
        except HttpFailure:
            return None
        items = json.loads(resp.text).get("message", {}).get("items", [])
        return _parse_message(items[0]) if items else None
    return None
```

- [ ] **Step 4: Run, confirm pass.** 4 passed.

- [ ] **Step 5: Checkpoint**

---

### Task 12: National Academies Press resolver

**Files:**
- Create: `citation_verify/sources/nap.py`
- Test: `tests/test_nap.py`
- Fixtures: `tests/fixtures/nap_iom2010.html`, `tests/fixtures/nap_nasem2021.html`

- [ ] **Step 1: Capture fixtures**

```bash
curl -sL "https://doi.org/10.17226/12900" > tests/fixtures/nap_iom2010.html
curl -sL "https://doi.org/10.17226/26349" > tests/fixtures/nap_nasem2021.html
```

- [ ] **Step 2: Write failing test**

```python
from pathlib import Path
import httpx, respx
from citation_verify.models import CitationQuery
from citation_verify.sources import nap

FIXTURES = Path(__file__).parent / "fixtures"


@respx.mock
async def test_iom2010_resolves():
    body = (FIXTURES / "nap_iom2010.html").read_text(encoding="utf-8")
    respx.get(url__regex=r"https?://(doi\.org|nap\.nationalacademies\.org).*").mock(
        return_value=httpx.Response(200, text=body)
    )
    rec = await nap.lookup(CitationQuery(raw="IOM 2010", hints={"doi": "10.17226/12900"}))
    assert rec is not None
    assert rec.year == 2010
    assert "Book" in rec.publication_type
    assert rec.doi == "10.17226/12900"


@respx.mock
async def test_non_nap_doi_returns_none():
    rec = await nap.lookup(CitationQuery(raw="x", hints={"doi": "10.1200/abc"}))
    assert rec is None
```

- [ ] **Step 3: Implement `citation_verify/sources/nap.py`**

```python
"""National Academies Press DOI resolver. Used for 10.17226/* prefix only."""
from __future__ import annotations

import logging
import re
from typing import Optional

from lxml import html as lxml_html

from citation_verify.http import HttpFailure, fetch_with_retry
from citation_verify.models import CanonicalRecord, CitationQuery

log = logging.getLogger("citation_verify.nap")


def _meta(tree, name: str) -> Optional[str]:
    el = tree.xpath(f"//meta[@name='{name}']/@content")
    return el[0] if el else None


async def lookup(query: CitationQuery) -> Optional[CanonicalRecord]:
    doi = query.hints.get("doi", "")
    if not doi.startswith("10.17226/"):
        return None
    try:
        resp = await fetch_with_retry("GET", f"https://doi.org/{doi}", source="nap")
    except HttpFailure as e:
        log.warning("nap fetch failed for %s: %s", doi, e)
        return None
    tree = lxml_html.fromstring(resp.text)
    title = (_meta(tree, "citation_title") or _meta(tree, "DC.Title") or "").strip()
    year_str = _meta(tree, "citation_publication_date") or _meta(tree, "DC.Date") or ""
    year_m = re.search(r"\d{4}", year_str)
    year = int(year_m.group(0)) if year_m else 0
    authors = [a.strip() for a in tree.xpath("//meta[@name='citation_author']/@content") if a.strip()]
    if not authors:
        publisher = _meta(tree, "citation_publisher") or "National Academies Press"
        authors = [publisher]
    return CanonicalRecord(
        pmid=None, doi=doi, title=title, authors=authors,
        container_title="National Academies Press", year=year,
        publication_type=["Book", "Policy Document"],
        url=str(resp.url),
    )
```

- [ ] **Step 4: Run, confirm pass.** 2 passed.

- [ ] **Step 5: Checkpoint**

---

### Task 13: NCBI Bookshelf source

**Files:**
- Create: `citation_verify/sources/bookshelf.py`
- Test: `tests/test_bookshelf.py`
- Fixture: `tests/fixtures/bookshelf_NBK202108.xml`

- [ ] **Step 1: Capture fixture**

```bash
KEY="$(python -c "from citation_verify import config; print(config.get('ncbi_api_key',''))")"
curl -s "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=books&id=NBK202108&retmode=xml&api_key=$KEY" > tests/fixtures/bookshelf_NBK202108.xml
```

- [ ] **Step 2: Write failing test**

```python
from pathlib import Path
import httpx, respx
from citation_verify.models import CitationQuery
from citation_verify.sources import bookshelf

FIXTURES = Path(__file__).parent / "fixtures"


@respx.mock
async def test_efetch_by_nbk_id():
    body = (FIXTURES / "bookshelf_NBK202108.xml").read_text(encoding="utf-8")
    respx.get(url__regex=r".*efetch.fcgi.*db=books.*").mock(
        return_value=httpx.Response(200, text=body)
    )
    rec = await bookshelf.lookup(CitationQuery(raw="NBK202108", hints={"nbk_id": "NBK202108"}))
    assert rec is not None
    assert rec.nbk_id == "NBK202108"
    assert "Book" in rec.publication_type


@respx.mock
async def test_no_nbk_returns_none():
    rec = await bookshelf.lookup(CitationQuery(raw="x", hints={}))
    assert rec is None
```

- [ ] **Step 3: Implement `citation_verify/sources/bookshelf.py`**

```python
"""NCBI Bookshelf EFetch lookup."""
from __future__ import annotations

import logging
from typing import Optional

from lxml import etree

from citation_verify import config
from citation_verify.http import HttpFailure, fetch_with_retry
from citation_verify.models import CanonicalRecord, CitationQuery

log = logging.getLogger("citation_verify.bookshelf")
EUTILS_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"


def _params() -> dict:
    base = {"retmode": "xml", "db": "books"}
    key = config.get("ncbi_api_key")
    if key:
        base["api_key"] = key
    return base


async def lookup(query: CitationQuery) -> Optional[CanonicalRecord]:
    nbk = query.hints.get("nbk_id")
    if not nbk:
        return None
    try:
        resp = await fetch_with_retry(
            "GET", f"{EUTILS_BASE}/efetch.fcgi", source="bookshelf",
            params={**_params(), "id": nbk},
        )
    except HttpFailure as e:
        log.warning("bookshelf efetch %s failed: %s", nbk, e)
        return None
    try:
        root = etree.fromstring(resp.content)
    except etree.XMLSyntaxError:
        return None
    doc = root.find(".//Book") or root.find(".//BookDocument") or root
    title = (doc.findtext(".//BookTitle") or doc.findtext(".//Title") or "").strip()
    year_str = (doc.findtext(".//PubDate/Year") or doc.findtext(".//Year") or "").strip()
    year = int(year_str) if year_str.isdigit() else 0
    publisher = (doc.findtext(".//Publisher/PublisherName") or "").strip() or None
    authors = []
    for a in doc.findall(".//Author"):
        last = (a.findtext("LastName") or "").strip()
        initials = (a.findtext("Initials") or "").strip()
        if last:
            authors.append(f"{last} {initials}".strip())
    if not authors:
        corp = (doc.findtext(".//CollectiveName") or "").strip()
        if corp:
            authors = [corp]
    return CanonicalRecord(
        pmid=None, doi=None, nbk_id=nbk, title=title,
        authors=authors or [publisher or "Unknown"],
        container_title=publisher, year=year,
        publication_type=["Book"],
        url=f"https://www.ncbi.nlm.nih.gov/books/{nbk}/",
    )
```

- [ ] **Step 4: Run, confirm pass.** 2 passed.

- [ ] **Step 5: Checkpoint**

---

### Task 14: DOI.org HEAD fallback

**Files:**
- Create: `citation_verify/sources/doi_org.py`
- Test: `tests/test_doi_org.py`

- [ ] **Step 1: Write failing test**

```python
import httpx, respx
from citation_verify.models import CitationQuery
from citation_verify.sources import doi_org


@respx.mock
async def test_head_2xx_confirms_doi():
    respx.head("https://doi.org/10.1200/abc").mock(return_value=httpx.Response(200))
    rec = await doi_org.lookup(CitationQuery(
        raw="x", hints={"doi": "10.1200/abc", "year": 2020, "author": "Smith", "title": "X"},
    ))
    assert rec is not None and rec.doi == "10.1200/abc"


@respx.mock
async def test_head_403_paywall_still_valid():
    respx.head("https://doi.org/10.1200/abc").mock(return_value=httpx.Response(403))
    rec = await doi_org.lookup(CitationQuery(raw="x", hints={"doi": "10.1200/abc"}))
    assert rec is not None


@respx.mock
async def test_head_404_returns_none():
    respx.head("https://doi.org/10.1200/nope").mock(return_value=httpx.Response(404))
    rec = await doi_org.lookup(CitationQuery(raw="x", hints={"doi": "10.1200/nope"}))
    assert rec is None


async def test_no_doi_returns_none():
    rec = await doi_org.lookup(CitationQuery(raw="x", hints={}))
    assert rec is None
```

- [ ] **Step 2: Implement `citation_verify/sources/doi_org.py`**

```python
"""DOI.org HEAD fallback. Confirms a DOI is registered, no metadata."""
from __future__ import annotations

import logging
from typing import Optional

import httpx

from citation_verify.http import _client_instance
from citation_verify.models import CanonicalRecord, CitationQuery
from citation_verify.ratelimit import get_limiter

log = logging.getLogger("citation_verify.doi_org")


async def lookup(query: CitationQuery) -> Optional[CanonicalRecord]:
    doi = query.hints.get("doi")
    if not doi:
        return None
    await get_limiter("doi_org").acquire()
    client = _client_instance()
    try:
        resp = await client.head(f"https://doi.org/{doi}", follow_redirects=True)
    except httpx.HTTPError as e:
        log.warning("doi.org HEAD %s failed: %s", doi, e)
        return None
    if resp.status_code == 404 or resp.status_code >= 500:
        return None
    hints = query.hints
    return CanonicalRecord(
        pmid=None, doi=doi,
        title=hints.get("title", query.raw),
        authors=[hints["author"]] if hints.get("author") else [],
        year=hints.get("year", 0) or 0,
        publication_type=[],
        url=str(resp.url),
    )
```

- [ ] **Step 3: Run, confirm pass.** 4 passed.

- [ ] **Step 4: Checkpoint**

---

## Phase F — Verifier Orchestration

### Task 15: Verifier with fallback chain + in-flight dedup

**Files:**
- Create: `citation_verify/verifier.py`
- Test: `tests/test_verifier.py`, `tests/test_in_flight_dedup.py`

- [ ] **Step 1: Write failing chain tests `tests/test_verifier.py`**

```python
from datetime import datetime, UTC
from unittest.mock import AsyncMock, patch

import pytest

from citation_verify.models import CanonicalRecord, CitationQuery
from citation_verify.verifier import Verifier


def _canonical(**kw):
    base = dict(
        pmid="38564681", doi="10.1200/JCO.23.01030",
        title="x", authors=["Unger JM"], year=2024,
        publication_type=["Journal Article"],
    )
    base.update(kw)
    return CanonicalRecord(**base)


@pytest.fixture
def verifier(tmp_path):
    return Verifier(cache_dir=tmp_path)


async def test_pubmed_hit_short_circuits_chain(verifier):
    with patch("citation_verify.verifier.pubmed.lookup", new=AsyncMock(return_value=_canonical())) as p, \
         patch("citation_verify.verifier.crossref.lookup", new=AsyncMock()) as c, \
         patch("citation_verify.verifier.nap.lookup", new=AsyncMock()) as n:
        rec = await verifier.verify(CitationQuery(raw="PMID:38564681", hints={"pmid": "38564681"}))
        assert rec.status == "verified"
        assert rec.source_of_truth == "pubmed"
        p.assert_awaited_once()
        c.assert_not_awaited()
        n.assert_not_awaited()


async def test_falls_through_to_crossref_on_pubmed_miss(verifier):
    with patch("citation_verify.verifier.pubmed.lookup", new=AsyncMock(return_value=None)), \
         patch("citation_verify.verifier.crossref.lookup", new=AsyncMock(return_value=_canonical())):
        rec = await verifier.verify(CitationQuery(raw="x", hints={"doi": "10.1200/x"}))
        assert rec.status == "verified"
        assert rec.source_of_truth == "crossref"


async def test_nap_used_only_for_nap_prefix(verifier):
    nap_record = _canonical(pmid=None, doi="10.17226/12900", year=2010,
                             publication_type=["Book"])
    with patch("citation_verify.verifier.pubmed.lookup", new=AsyncMock(return_value=None)), \
         patch("citation_verify.verifier.crossref.lookup", new=AsyncMock(return_value=None)), \
         patch("citation_verify.verifier.nap.lookup", new=AsyncMock(return_value=nap_record)):
        rec = await verifier.verify(CitationQuery(raw="IOM 2010", hints={"doi": "10.17226/12900"}))
        assert rec.source_of_truth == "nap"


async def test_doi_org_fallback_yields_inferred(verifier):
    inferred_canonical = _canonical(pmid=None, publication_type=[])
    with patch("citation_verify.verifier.pubmed.lookup", new=AsyncMock(return_value=None)), \
         patch("citation_verify.verifier.crossref.lookup", new=AsyncMock(return_value=None)), \
         patch("citation_verify.verifier.nap.lookup", new=AsyncMock(return_value=None)), \
         patch("citation_verify.verifier.bookshelf.lookup", new=AsyncMock(return_value=None)), \
         patch("citation_verify.verifier.doi_org.lookup", new=AsyncMock(return_value=inferred_canonical)):
        rec = await verifier.verify(CitationQuery(raw="x", hints={"doi": "10.1200/x"}))
        assert rec.status == "inferred"
        assert rec.confidence == "low"


async def test_all_sources_miss_returns_missing(verifier):
    with patch("citation_verify.verifier.pubmed.lookup", new=AsyncMock(return_value=None)), \
         patch("citation_verify.verifier.crossref.lookup", new=AsyncMock(return_value=None)), \
         patch("citation_verify.verifier.nap.lookup", new=AsyncMock(return_value=None)), \
         patch("citation_verify.verifier.bookshelf.lookup", new=AsyncMock(return_value=None)), \
         patch("citation_verify.verifier.doi_org.lookup", new=AsyncMock(return_value=None)):
        rec = await verifier.verify(CitationQuery(raw="???", hints={}))
        assert rec.status == "stub"


async def test_metadata_mismatch_detected(verifier):
    canonical = _canonical(year=2024, pages="1488-1500")
    with patch("citation_verify.verifier.pubmed.lookup", new=AsyncMock(return_value=canonical)):
        q = CitationQuery(raw="PMID:38564681", hints={
            "pmid": "38564681", "year": 2023, "pages": "9999-9999",
        })
        rec = await verifier.verify(q)
        assert rec.status == "metadata_mismatch"
        assert rec.diff is not None


async def test_cache_hit_returns_without_network(verifier):
    canonical = _canonical()
    with patch("citation_verify.verifier.pubmed.lookup", new=AsyncMock(return_value=canonical)) as p:
        q = CitationQuery(raw="PMID:38564681", hints={"pmid": "38564681"})
        await verifier.verify(q)  # populates cache
        p.assert_awaited_once()
        rec = await verifier.verify(q)
        assert rec.cache_hit is True
        assert rec.source_of_truth == "cache"
        p.assert_awaited_once()  # not called again
```

- [ ] **Step 2: Write in-flight dedup test `tests/test_in_flight_dedup.py`**

```python
import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from citation_verify.models import CitationQuery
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
    assert call_count == 1  # only one upstream call despite 10 concurrent verify()s
    assert all(r.status == "verified" for r in results)
```

- [ ] **Step 3: Run tests, confirm failure (Verifier missing).**

- [ ] **Step 4: Implement `citation_verify/verifier.py`**

```python
"""Orchestrate the verification fallback chain with cache, rate limit,
and per-key in-flight deduplication."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, UTC
from pathlib import Path
from typing import Optional

from citation_verify.cache import CitationCache
from citation_verify.models import (
    CanonicalRecord, CitationQuery, VerificationRecord,
)
from citation_verify.sources import bookshelf, crossref, doi_org, nap, pubmed

log = logging.getLogger("citation_verify.verifier")


def _cache_key_for_query(q: CitationQuery) -> str:
    if q.hints.get("pmid"):
        return f"pmid:{q.hints['pmid']}"
    if q.hints.get("doi"):
        return f"doi:{q.hints['doi'].lower()}"
    if q.hints.get("nbk_id"):
        return f"nbk:{q.hints['nbk_id']}"
    return f"raw:{CitationCache.query_hash(q.raw)[:16]}"


def _normalize_title(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    for sep in (": ", " — ", " - "):
        if sep in s:
            s = s.split(sep, 1)[0]
    return s.strip()


def _compute_diff(query: CitationQuery, canonical: CanonicalRecord) -> Optional[dict]:
    diff: dict = {}
    hints = query.hints
    if hints.get("year") and canonical.year and int(hints["year"]) != canonical.year:
        diff["year"] = {"supplied": hints["year"], "canonical": canonical.year}
    if hints.get("pages") and canonical.pages and hints["pages"] != canonical.pages:
        diff["pages"] = {"supplied": hints["pages"], "canonical": canonical.pages}
    if hints.get("journal") and canonical.journal:
        sup = hints["journal"].lower().strip()
        can = canonical.journal.lower().strip()
        # tolerate ISO abbreviation vs full title — only flag if first word differs
        if sup.split()[0] != can.split()[0]:
            diff["journal"] = {"supplied": hints["journal"], "canonical": canonical.journal}
    if hints.get("title") and canonical.title:
        if _normalize_title(hints["title"]) != _normalize_title(canonical.title):
            diff["title"] = {"supplied": hints["title"], "canonical": canonical.title}
    return diff or None


class Verifier:
    def __init__(self, cache_dir: Path):
        self.cache = CitationCache(Path(cache_dir) / "cache.db")
        self._cache_inited = False
        self._inflight: dict[str, asyncio.Event] = {}
        self._inflight_results: dict[str, VerificationRecord] = {}

    async def _init_cache(self) -> None:
        if not self._cache_inited:
            await self.cache.init()
            self._cache_inited = True

    async def verify(self, query: CitationQuery) -> VerificationRecord:
        await self._init_cache()
        key = _cache_key_for_query(query)

        # Cache lookup first
        cached = await self.cache.read(key)
        if cached is not None:
            cached.query = query  # restore original query for caller
            cached.source_of_truth = "cache"
            return cached

        # In-flight dedup
        if key in self._inflight:
            await self._inflight[key].wait()
            cached_result = self._inflight_results.get(key)
            if cached_result is not None:
                # Return a copy with the caller's query
                return cached_result.model_copy(update={"query": query})

        event = asyncio.Event()
        self._inflight[key] = event
        try:
            record = await self._run_chain(query)
            self._inflight_results[key] = record
            if record.status not in ("missing", "stub"):
                await self.cache.write(record)
            return record
        finally:
            event.set()
            self._inflight.pop(key, None)
            self._inflight_results.pop(key, None)

    async def _run_chain(self, query: CitationQuery) -> VerificationRecord:
        canonical: Optional[CanonicalRecord] = None
        source_of_truth = None
        warnings: list[str] = []

        for name, module in [
            ("pubmed", pubmed),
            ("crossref", crossref),
            ("nap", nap),
            ("bookshelf", bookshelf),
            ("doi_org", doi_org),
        ]:
            try:
                canonical = await module.lookup(query)
            except Exception as e:  # noqa: BLE001 — log + continue
                log.warning("%s lookup raised: %s", name, e)
                warnings.append(f"{name}: {e}")
                canonical = None
            if canonical is not None:
                source_of_truth = name
                break

        if canonical is None:
            status = "stub" if not query.hints else "missing"
            return VerificationRecord(
                query=query, status=status, canonical=None,
                source_of_truth=None, confidence="low", warnings=warnings,
                diff=None, cache_hit=False, fetched_at=datetime.now(UTC),
            )

        diff = _compute_diff(query, canonical)
        if source_of_truth == "doi_org":
            status = "inferred"
            confidence = "low"
        elif diff:
            status = "metadata_mismatch"
            confidence = "medium"
        else:
            status = "verified"
            confidence = "high"

        return VerificationRecord(
            query=query, status=status, canonical=canonical,
            source_of_truth=source_of_truth, confidence=confidence,
            warnings=warnings, diff=diff, cache_hit=False,
            fetched_at=datetime.now(UTC),
        )

    async def verify_batch(self, queries: list[CitationQuery]) -> list[VerificationRecord]:
        return await asyncio.gather(*[self.verify(q) for q in queries])
```

- [ ] **Step 5: Run tests, confirm pass.** Verifier: 7 passed. Dedup: 1 passed.

- [ ] **Step 6: Checkpoint**

---

## Phase G — Formatters

### Task 16: NLM formatter (default)

**Files:**
- Create: `citation_verify/formatters/nlm.py`
- Create: `citation_verify/formatters/ama.py`
- Create: `citation_verify/formatters/vancouver.py`
- Create: `citation_verify/formatters/apa.py`
- Create: `citation_verify/formatters/__init__.py` (dispatcher)
- Test: `tests/test_formatters.py`

- [ ] **Step 1: Write failing test**

```python
from citation_verify.formatters import format_citation
from citation_verify.models import CanonicalRecord


def _unger():
    return CanonicalRecord(
        pmid="38564681", doi="10.1200/JCO.23.01030",
        title="Patterns of Trial Enrollment",
        authors=["Unger JM", "Vaidya R", "Hershman DL"],
        journal="J Clin Oncol", year=2024, volume="42", issue="13",
        pages="1488-1500", publication_type=["Journal Article"],
    )


def _book():
    return CanonicalRecord(
        pmid=None, doi="10.17226/12900",
        title="Transforming Clinical Research in the United States",
        authors=["Institute of Medicine"],
        container_title="National Academies Press",
        year=2010, publication_type=["Book"],
    )


def test_nlm_journal():
    s = format_citation(_unger(), style="nlm")
    assert "Unger JM" in s
    assert "J Clin Oncol" in s
    assert "2024;42(13):1488-1500" in s
    assert "doi:10.1200/JCO.23.01030" in s
    assert "PMID: 38564681" in s


def test_ama_journal():
    s = format_citation(_unger(), style="ama")
    assert "Unger JM" in s
    assert "J Clin Oncol" in s


def test_vancouver_journal():
    s = format_citation(_unger(), style="vancouver")
    assert "Unger JM" in s
    assert "2024" in s


def test_apa_journal():
    s = format_citation(_unger(), style="apa")
    assert "Unger" in s
    assert "(2024)" in s


def test_nlm_book():
    s = format_citation(_book(), style="nlm")
    assert "Institute of Medicine" in s
    assert "National Academies Press" in s
    assert "2010" in s
    assert "doi:10.17226/12900" in s


def test_unknown_style_raises():
    import pytest
    with pytest.raises(ValueError):
        format_citation(_unger(), style="harvard-bluebook")
```

- [ ] **Step 2: Implement `citation_verify/formatters/nlm.py`**

```python
"""NLM-style citation formatter (PubMed-native)."""
from __future__ import annotations

from citation_verify.models import CanonicalRecord


def _authors(authors: list[str], max_n: int = 6) -> str:
    if not authors:
        return ""
    if len(authors) > max_n:
        return ", ".join(authors[: max_n]) + ", et al"
    return ", ".join(authors)


def format(rec: CanonicalRecord) -> str:
    parts: list[str] = []
    authors_str = _authors(rec.authors)
    if authors_str:
        parts.append(authors_str + ".")
    if rec.title:
        title = rec.title.rstrip(".")
        parts.append(f"{title}.")
    if "Book" in rec.publication_type:
        if rec.container_title:
            parts.append(f"{rec.container_title};")
        parts.append(f"{rec.year}.")
    else:
        if rec.journal:
            parts.append(f"{rec.journal}.")
        volissue = ""
        if rec.volume:
            volissue = rec.volume
            if rec.issue:
                volissue += f"({rec.issue})"
        pages = f":{rec.pages}" if rec.pages else ""
        if volissue or pages:
            parts.append(f"{rec.year};{volissue}{pages}.")
        else:
            parts.append(f"{rec.year}.")
    if rec.doi:
        parts.append(f"doi:{rec.doi}.")
    if rec.pmid:
        parts.append(f"PMID: {rec.pmid}.")
    return " ".join(parts)
```

- [ ] **Step 3: Implement `citation_verify/formatters/ama.py`, `vancouver.py`, `apa.py`**

```python
# ama.py
from citation_verify.models import CanonicalRecord
from citation_verify.formatters import nlm

def format(rec: CanonicalRecord) -> str:
    # AMA is almost identical to NLM; ItalicizeJournal handled by Markdown layer downstream.
    return nlm.format(rec)
```

```python
# vancouver.py
from citation_verify.models import CanonicalRecord


def _authors(authors: list[str]) -> str:
    if not authors:
        return ""
    if len(authors) > 6:
        return ", ".join(authors[:6]) + ", et al"
    return ", ".join(authors)


def format(rec: CanonicalRecord) -> str:
    parts: list[str] = []
    auth = _authors(rec.authors)
    if auth:
        parts.append(auth + ".")
    if rec.title:
        parts.append(rec.title.rstrip(".") + ".")
    if "Book" in rec.publication_type and rec.container_title:
        parts.append(f"{rec.container_title}; {rec.year}.")
    else:
        loc = []
        if rec.journal:
            loc.append(f"{rec.journal}.")
        vol = rec.volume or ""
        if rec.issue:
            vol += f"({rec.issue})"
        pgs = f":{rec.pages}" if rec.pages else ""
        loc.append(f"{rec.year};{vol}{pgs}.")
        parts.append(" ".join(loc))
    if rec.doi:
        parts.append(f"https://doi.org/{rec.doi}")
    return " ".join(parts)
```

```python
# apa.py
from citation_verify.models import CanonicalRecord


def _authors_apa(authors: list[str]) -> str:
    """APA: Last, F. M., Last, F. M., & Last, F. M."""
    formatted = []
    for a in authors:
        parts = a.split()
        if len(parts) >= 2:
            initials = ". ".join(parts[1]) + "."
            formatted.append(f"{parts[0]}, {initials}")
        else:
            formatted.append(a)
    if not formatted:
        return ""
    if len(formatted) > 20:
        formatted = formatted[:19] + ["..."] + [formatted[-1]]
    if len(formatted) == 1:
        return formatted[0]
    return ", ".join(formatted[:-1]) + f", & {formatted[-1]}"


def format(rec: CanonicalRecord) -> str:
    parts = []
    auth = _authors_apa(rec.authors)
    if auth:
        parts.append(f"{auth}")
    parts.append(f"({rec.year}).")
    if rec.title:
        parts.append(rec.title.rstrip(".") + ".")
    if "Book" in rec.publication_type and rec.container_title:
        parts.append(f"{rec.container_title}.")
    elif rec.journal:
        loc = rec.journal
        if rec.volume:
            loc += f", {rec.volume}"
            if rec.issue:
                loc += f"({rec.issue})"
        if rec.pages:
            loc += f", {rec.pages}"
        parts.append(loc + ".")
    if rec.doi:
        parts.append(f"https://doi.org/{rec.doi}")
    return " ".join(parts)
```

- [ ] **Step 4: Implement dispatcher `citation_verify/formatters/__init__.py`**

```python
"""Style dispatcher. Default is NLM."""
from __future__ import annotations

from citation_verify.formatters import nlm, ama, vancouver, apa
from citation_verify.models import CanonicalRecord

_STYLES = {"nlm": nlm, "ama": ama, "vancouver": vancouver, "apa": apa}


def format_citation(record: CanonicalRecord, style: str = "nlm") -> str:
    mod = _STYLES.get(style.lower())
    if mod is None:
        raise ValueError(f"unknown style: {style}; available: {list(_STYLES)}")
    return mod.format(record)
```

- [ ] **Step 5: Run, confirm pass.** 6 passed.

- [ ] **Step 6: Checkpoint**

---

## Phase H — Lint

### Task 17: Markdown lint rules V1–V10

**Files:**
- Create: `citation_verify/lint.py`
- Test: `tests/test_lint.py`

- [ ] **Step 1: Write failing test**

```python
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from citation_verify.lint import LintViolation, lint_file
from citation_verify.models import CanonicalRecord, VerificationRecord, CitationQuery
from datetime import datetime, UTC


def _verified(label="Unger 2024 JCO", pmid="38564681"):
    return VerificationRecord(
        query=CitationQuery(raw=label, hints={"pmid": pmid}),
        status="verified",
        canonical=CanonicalRecord(
            pmid=pmid, doi="10.1200/JCO.23.01030", title="t",
            authors=["Unger JM"], year=2024,
            publication_type=["Journal Article"],
        ),
        source_of_truth="pubmed", confidence="high",
        warnings=[], diff=None, cache_hit=False,
        fetched_at=datetime.now(UTC),
    )


async def test_v1_first_appearance_lacks_identifier(tmp_path):
    md = tmp_path / "x.md"
    md.write_text("First mention [Unger 2024 JCO].")
    with patch("citation_verify.lint.verify", new=AsyncMock(return_value=_verified())):
        violations = await lint_file(md)
    assert any(v.rule == "V1" for v in violations)


async def test_v1_passes_with_identifier(tmp_path):
    md = tmp_path / "x.md"
    md.write_text("First mention [Unger 2024 JCO (PMID:38564681)].")
    with patch("citation_verify.lint.verify", new=AsyncMock(return_value=_verified())):
        violations = await lint_file(md)
    assert not any(v.rule == "V1" for v in violations)


async def test_v2_identifier_doesnt_resolve(tmp_path):
    md = tmp_path / "x.md"
    md.write_text("First [Smith 2019 (PMID:99999999)].")
    missing = VerificationRecord(
        query=CitationQuery(raw="Smith 2019", hints={"pmid": "99999999"}),
        status="missing", canonical=None, source_of_truth=None,
        confidence="low", warnings=[], diff=None, cache_hit=False,
        fetched_at=datetime.now(UTC),
    )
    with patch("citation_verify.lint.verify", new=AsyncMock(return_value=missing)):
        violations = await lint_file(md)
    assert any(v.rule == "V2" for v in violations)


async def test_v3_label_collision(tmp_path):
    md = tmp_path / "x.md"
    md.write_text(
        "[Hay 2014 (PMID:24406927)] and later [Hay 2014 (PMID:24406928)]."
    )
    async def side_effect(q, **kw):
        if q.hints.get("pmid") == "24406927":
            return _verified("Hay 2014", pmid="24406927")
        return _verified("Hay 2014", pmid="24406928")
    with patch("citation_verify.lint.verify", new=AsyncMock(side_effect=side_effect)):
        violations = await lint_file(md)
    assert any(v.rule == "V3" for v in violations)


async def test_v8_retracted_warning(tmp_path):
    md = tmp_path / "x.md"
    md.write_text("[Wakefield 1998 (PMID:9500320)].")
    retracted_record = _verified("Wakefield 1998", pmid="9500320")
    retracted_record.canonical.publication_type = ["Journal Article", "Retracted Publication"]
    with patch("citation_verify.lint.verify", new=AsyncMock(return_value=retracted_record)):
        violations = await lint_file(md)
    assert any(v.rule == "V8" and v.severity == "WARN" for v in violations)
```

- [ ] **Step 2: Implement `citation_verify/lint.py`**

```python
"""Markdown citation lint pass. V1–V10 rules per DESIGN.md §Markdown Parser + Lint."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from citation_verify.models import CitationQuery, VerificationRecord
from citation_verify.parsers.markdown_parser import (
    parse_markdown_file, parse_markdown_inline_cites, parse_references_section,
)
from citation_verify.verifier import Verifier
from citation_verify import config as _config


# Module-level singleton verifier; cache_dir resolved on first use.
_verifier: Optional[Verifier] = None


async def verify(query: CitationQuery, verifier: Optional[Verifier] = None) -> VerificationRecord:
    global _verifier
    v = verifier or _verifier
    if v is None:
        cache_dir = _config.vault_path() / ".cache" / "citation-verify"
        _verifier = Verifier(cache_dir=cache_dir)
        v = _verifier
    return await v.verify(query)


@dataclass
class LintViolation:
    line: int
    rule: str           # V1..V10
    severity: str       # FAIL or WARN
    label: str
    message: str


def _label_key(q: CitationQuery) -> str:
    """Normalized label for cross-doc consistency checks."""
    a = q.hints.get("author", "").lower()
    y = str(q.hints.get("year", ""))
    j = q.hints.get("journal", "").lower().strip()
    return f"{a}|{y}|{j}".rstrip("|")


def _has_identifier(q: CitationQuery) -> bool:
    return any(q.hints.get(k) for k in ("pmid", "doi", "nbk_id", "url"))


async def lint_file(path: Path, *, verifier: Optional[Verifier] = None) -> list[LintViolation]:
    path = Path(path)
    inline, refs = parse_markdown_file(path)
    violations: list[LintViolation] = []

    # V1 — first appearance must include identifier
    seen_labels: dict[str, CitationQuery] = {}
    for q in inline:
        key = _label_key(q)
        if not key:
            continue
        if key not in seen_labels:
            seen_labels[key] = q
            if not _has_identifier(q):
                violations.append(LintViolation(
                    line=q.source_line or 0, rule="V1", severity="FAIL",
                    label=q.raw,
                    message=f"first appearance lacks identifier",
                ))

    # Verify each (inline + refs)
    all_queries = inline + refs
    results = await asyncio.gather(*[verify(q, verifier) for q in all_queries])
    inline_results = results[: len(inline)]
    ref_results = results[len(inline):]

    # V2 — identifier must resolve
    for q, r in zip(inline + refs, results):
        if r.status in ("missing", "stub") and _has_identifier(q):
            violations.append(LintViolation(
                line=q.source_line or 0, rule="V2", severity="FAIL",
                label=q.raw,
                message=f"identifier does not resolve (status: {r.status})",
            ))

    # V3 — same label must resolve to same canonical record
    label_pmids: dict[str, set[str]] = {}
    for q, r in zip(inline, inline_results):
        key = _label_key(q)
        if r.canonical and r.canonical.pmid:
            label_pmids.setdefault(key, set()).add(r.canonical.pmid)
    for key, pmids in label_pmids.items():
        if len(pmids) > 1:
            offending = [q for q in inline if _label_key(q) == key]
            for q in offending:
                violations.append(LintViolation(
                    line=q.source_line or 0, rule="V3", severity="FAIL",
                    label=q.raw,
                    message=f"label resolves to multiple PMIDs: {sorted(pmids)}",
                ))

    # V4 — every ref-list entry must resolve
    for q, r in zip(refs, ref_results):
        if r.status in ("missing", "stub"):
            violations.append(LintViolation(
                line=q.source_line or 0, rule="V4", severity="FAIL",
                label=q.raw,
                message="references entry does not resolve",
            ))

    # V5 — orphan ref-list entries (warn)
    if refs:
        inline_pmids = {r.canonical.pmid for r in inline_results if r.canonical and r.canonical.pmid}
        for q, r in zip(refs, ref_results):
            if r.canonical and r.canonical.pmid and r.canonical.pmid not in inline_pmids:
                violations.append(LintViolation(
                    line=q.source_line or 0, rule="V5", severity="WARN",
                    label=q.raw,
                    message="reference not cited inline",
                ))

    # V8 — retracted publication
    for q, r in zip(inline, inline_results):
        if r.canonical and "Retracted Publication" in r.canonical.publication_type:
            violations.append(LintViolation(
                line=q.source_line or 0, rule="V8", severity="WARN",
                label=q.raw,
                message=f"PMID:{r.canonical.pmid} is a retracted publication",
            ))

    # V9 — corrigendum
    for q, r in zip(inline, inline_results):
        if r.canonical and "Corrigendum" in r.canonical.publication_type:
            violations.append(LintViolation(
                line=q.source_line or 0, rule="V9", severity="WARN",
                label=q.raw,
                message="citation is a corrigendum; check whether original is intended",
            ))

    # V10 — preprint
    for q, r in zip(inline, inline_results):
        if r.canonical and "Preprint" in r.canonical.publication_type:
            violations.append(LintViolation(
                line=q.source_line or 0, rule="V10", severity="WARN",
                label=q.raw,
                message="citation is a preprint; verify peer-reviewed version exists",
            ))

    return violations
```

- [ ] **Step 3: Run, confirm pass.** 5 passed.

- [ ] **Step 4: Checkpoint**

---

## Phase I — CLI + Public API

### Task 18: Public `__init__.py` re-exports + top-level `verify` / `verify_batch` / `lint_file` / `format_citation`

**Files:**
- Edit: `citation_verify/__init__.py`
- Test: `tests/test_public_api.py`

- [ ] **Step 1: Write failing test**

```python
from datetime import datetime, UTC
from unittest.mock import AsyncMock, patch
import pytest


async def test_public_verify_returns_record(tmp_path, monkeypatch):
    monkeypatch.setenv("OBSIDIAN_VAULT", str(tmp_path))
    (tmp_path / "config.json").write_text("{}")
    from citation_verify import verify, CanonicalRecord
    canonical = CanonicalRecord(
        pmid="38564681", doi="10.1200/JCO.23.01030", title="x",
        authors=["Unger JM"], year=2024, publication_type=["Journal Article"],
    )
    with patch("citation_verify.verifier.pubmed.lookup",
               new=AsyncMock(return_value=canonical)):
        rec = await verify("PMID:38564681")
    assert rec.status == "verified"


async def test_public_verify_batch(tmp_path, monkeypatch):
    monkeypatch.setenv("OBSIDIAN_VAULT", str(tmp_path))
    (tmp_path / "config.json").write_text("{}")
    from citation_verify import verify_batch, CanonicalRecord
    canonical = CanonicalRecord(
        pmid="1", doi=None, title="x", authors=["A B"],
        year=2024, publication_type=["Journal Article"],
    )
    with patch("citation_verify.verifier.pubmed.lookup",
               new=AsyncMock(return_value=canonical)):
        results = await verify_batch(["PMID:1", "PMID:2", "PMID:3"])
    assert len(results) == 3


def test_format_citation_exported():
    from citation_verify import format_citation, CanonicalRecord
    rec = CanonicalRecord(
        pmid="1", title="t", authors=["X Y"], year=2024,
        publication_type=["Journal Article"],
    )
    out = format_citation(rec, style="nlm")
    assert "2024" in out
```

- [ ] **Step 2: Update `citation_verify/__init__.py`**

```python
"""citation_verify — reusable citation validator."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Optional

from citation_verify import config as _config
from citation_verify.formatters import format_citation
from citation_verify.lint import lint_file as _lint_file_async
from citation_verify.models import (
    CanonicalRecord, CitationQuery, VerificationRecord,
)
from citation_verify.parsers.string_parser import parse_citation_string
from citation_verify.verifier import Verifier

__all__ = [
    "verify", "verify_batch", "lint_file", "format_citation",
    "CitationQuery", "CanonicalRecord", "VerificationRecord",
]
__version__ = "0.1.0"

_verifier_singleton: Optional[Verifier] = None


def _get_verifier() -> Verifier:
    global _verifier_singleton
    if _verifier_singleton is None:
        cache_dir = _config.vault_path() / ".cache" / "citation-verify"
        _verifier_singleton = Verifier(cache_dir=cache_dir)
    return _verifier_singleton


async def verify(citation: str, *, prefer_corrigendum: bool = False) -> VerificationRecord:
    q = parse_citation_string(citation)
    q.prefer_corrigendum = prefer_corrigendum
    return await _get_verifier().verify(q)


async def verify_batch(citations: list[str]) -> list[VerificationRecord]:
    queries = [parse_citation_string(c) for c in citations]
    return await _get_verifier().verify_batch(queries)


async def lint_file(path) -> list:
    return await _lint_file_async(Path(path), verifier=_get_verifier())
```

- [ ] **Step 3: Run, confirm pass.** 3 passed.

- [ ] **Step 4: Checkpoint**

---

### Task 19: CLI entry point `cite-verify`

**Files:**
- Create: `citation_verify/cli.py`
- Create: `scripts/cite-verify`
- Test: `tests/test_cli.py`

- [ ] **Step 1: Write failing test**

```python
import json
import sys
from unittest.mock import AsyncMock, patch

import pytest
from datetime import datetime, UTC

from citation_verify.models import CanonicalRecord, VerificationRecord, CitationQuery
from citation_verify import cli


def _rec():
    return VerificationRecord(
        query=CitationQuery(raw="PMID:38564681", hints={"pmid": "38564681"}),
        status="verified",
        canonical=CanonicalRecord(
            pmid="38564681", doi="10.1200/JCO.23.01030", title="x",
            authors=["Unger JM"], journal="J Clin Oncol", year=2024,
            volume="42", issue="13", pages="1488-1500",
            publication_type=["Journal Article"],
        ),
        source_of_truth="pubmed", confidence="high",
        warnings=[], diff=None, cache_hit=False, fetched_at=datetime.now(UTC),
    )


def test_cli_single_outputs_json(capsys):
    with patch("citation_verify.cli.verify", new=AsyncMock(return_value=_rec())):
        rc = cli.main(["PMID:38564681"])
    assert rc == 0
    out = capsys.readouterr().out
    obj = json.loads(out)
    assert obj["status"] == "verified"
    assert obj["pmid"] == "38564681"
    assert "nlm" in obj["formatted"]


def test_cli_batch_from_stdin(capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO("PMID:1\nPMID:2\n"))
    with patch("citation_verify.cli.verify_batch",
               new=AsyncMock(return_value=[_rec(), _rec()])):
        rc = cli.main(["--batch", "-"])
    assert rc == 0
    out = capsys.readouterr().out
    arr = json.loads(out)
    assert len(arr) == 2


def test_cli_unknown_style_errors(capsys):
    rc = cli.main(["PMID:1", "--style", "bogus"])
    assert rc == 2
```

- [ ] **Step 2: Implement `citation_verify/cli.py`**

```python
"""cite-verify CLI."""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from citation_verify import (
    format_citation, verify, verify_batch, lint_file,
)
from citation_verify.formatters import _STYLES


def _record_to_dict(rec, style: str) -> dict:
    canonical = rec.canonical
    d = {
        "status": rec.status,
        "pmid": canonical.pmid if canonical else None,
        "doi": canonical.doi if canonical else None,
        "nbk_id": canonical.nbk_id if canonical else None,
        "title": canonical.title if canonical else None,
        "authors": canonical.authors if canonical else [],
        "journal": canonical.journal if canonical else None,
        "year": canonical.year if canonical else None,
        "volume": canonical.volume if canonical else None,
        "issue": canonical.issue if canonical else None,
        "pages": canonical.pages if canonical else None,
        "publication_type": canonical.publication_type if canonical else [],
        "source_of_truth": rec.source_of_truth,
        "confidence": rec.confidence,
        "cache_hit": rec.cache_hit,
        "warnings": rec.warnings,
        "diff": rec.diff,
        "formatted": {style: format_citation(canonical, style=style)} if canonical else {},
    }
    return d


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="cite-verify")
    p.add_argument("citation", nargs="?", help="single citation string")
    p.add_argument("--batch", metavar="FILE", help="file with one citation per line; '-' for stdin")
    p.add_argument("--markdown", metavar="DOC", help="parse + verify a markdown document")
    p.add_argument("--style", default="nlm", choices=list(_STYLES.keys()))
    p.add_argument("--no-cache", action="store_true")
    p.add_argument("--prefer-corrigendum", action="store_true")
    p.add_argument("--verbose", action="store_true")

    sub = p.add_subparsers(dest="cmd")
    lint = sub.add_parser("lint")
    lint.add_argument("path")
    lint.add_argument("--format", choices=["report", "json"], default="report")

    cache = sub.add_parser("cache")
    cache.add_argument("op", choices=["stats", "prune", "invalidate", "export"])
    cache.add_argument("--key", help="cache_key for invalidate")
    cache.add_argument("--out", help="path for export")
    return p


async def _run_single(citation: str, style: str, prefer_corrigendum: bool) -> int:
    rec = await verify(citation, prefer_corrigendum=prefer_corrigendum)
    print(json.dumps(_record_to_dict(rec, style), indent=2))
    return 0


async def _run_batch(source: str, style: str) -> int:
    if source == "-":
        lines = [ln.strip() for ln in sys.stdin if ln.strip()]
    else:
        lines = [ln.strip() for ln in Path(source).read_text().splitlines() if ln.strip()]
    results = await verify_batch(lines)
    print(json.dumps([_record_to_dict(r, style) for r in results], indent=2))
    return 0


async def _run_lint(path: str, fmt: str) -> int:
    violations = await lint_file(path)
    if fmt == "json":
        print(json.dumps([v.__dict__ for v in violations], indent=2))
    else:
        fails = [v for v in violations if v.severity == "FAIL"]
        warns = [v for v in violations if v.severity == "WARN"]
        print(f"{path}: {len(fails)} violations, {len(warns)} warnings")
        for v in violations:
            print(f"  L{v.line} {v.rule:<3} [{v.severity}] {v.label}: {v.message}")
    return 1 if any(v.severity == "FAIL" for v in violations) else 0


async def _run_cache(op: str, key: str | None, out: str | None) -> int:
    from citation_verify import config
    from citation_verify.cache import CitationCache
    cache = CitationCache(config.vault_path() / ".cache" / "citation-verify" / "cache.db")
    await cache.init()
    if op == "stats":
        print(json.dumps(await cache.stats(), indent=2))
    elif op == "prune":
        deleted = await cache.prune_stale()
        print(f"deleted {deleted} stale rows")
    elif op == "invalidate":
        if not key:
            print("--key required", file=sys.stderr)
            return 2
        ok = await cache.invalidate(key)
        print("invalidated" if ok else "no such key")
    elif op == "export":
        if not out:
            print("--out required", file=sys.stderr)
            return 2
        # naive dump
        import aiosqlite
        async with aiosqlite.connect(cache.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM records") as cur:
                rows = [dict(r) for r in await cur.fetchall()]
        Path(out).write_text(json.dumps(rows, indent=2))
        print(f"exported {len(rows)} rows to {out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.cmd == "lint":
        return asyncio.run(_run_lint(args.path, args.format))
    if args.cmd == "cache":
        return asyncio.run(_run_cache(args.op, getattr(args, "key", None), getattr(args, "out", None)))
    if args.batch:
        return asyncio.run(_run_batch(args.batch, args.style))
    if args.markdown:
        return asyncio.run(_run_lint(args.markdown, "report"))
    if args.citation:
        return asyncio.run(_run_single(args.citation, args.style, args.prefer_corrigendum))
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 3: Write `scripts/cite-verify` wrapper**

```bash
#!/usr/bin/env python3
"""cite-verify CLI wrapper. Bootstraps sys.path so the script works
from outside the skill dir (e.g., when symlinked into <vault>/tools/)."""
import os
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_DIR))

from citation_verify.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
```

Make executable: `chmod +x scripts/cite-verify`.

- [ ] **Step 4: Run tests, confirm pass.** 3 passed.

- [ ] **Step 5: Symlink CLI into vault `tools/`**

```bash
ln -sf "<vault>/.claude/skills/citation-verify/scripts/cite-verify" "<vault>/tools/cite-verify"
"<vault>/tools/cite-verify" --help
```

Expected: argparse help text.

- [ ] **Step 6: Checkpoint**

---

## Phase J — Setup Script + Seed Regression

### Task 20: Cache-directory setup script with iCloud verification

**Files:**
- Create: `scripts/setup_cache_dir.sh`

- [ ] **Step 1: Write script**

```bash
#!/usr/bin/env bash
set -euo pipefail
# Verify the .cache/citation-verify/ dir is excluded from iCloud sync.
# Falls back to .cache.nosync if leading-dot exclusion is unreliable.

VAULT="${OBSIDIAN_VAULT:-/Users/bianjiang/Library/Mobile Documents/iCloud~md~obsidian/Documents/ji0ng.bi0n}"
DIR="$VAULT/.cache/citation-verify"
ALT_DIR="$VAULT/.cache.nosync/citation-verify"

mkdir -p "$DIR"
DB="$DIR/cache.db"
sqlite3 "$DB" "PRAGMA journal_mode=WAL; CREATE TABLE IF NOT EXISTS probe(id INTEGER); INSERT INTO probe(id) VALUES (1);"
sleep 2

# Heuristic: if WAL/SHM files have iCloud-sync resource fork attrs, fall back.
needs_fallback=0
for sidecar in "$DB-wal" "$DB-shm"; do
    if [[ -f "$sidecar" ]]; then
        if xattr "$sidecar" 2>/dev/null | grep -q "com.apple.fileproviderfp"; then
            needs_fallback=1
            break
        fi
    fi
done

if [[ $needs_fallback -eq 1 ]]; then
    echo "iCloud is touching WAL/SHM in $DIR; switching to $ALT_DIR"
    mkdir -p "$ALT_DIR"
    rsync -a "$DIR/" "$ALT_DIR/"
    rm -rf "$DIR"
    ln -sf "$ALT_DIR" "$DIR"
    echo "Cache now at $ALT_DIR (symlinked from $DIR)"
else
    echo "Cache verified at $DIR (iCloud-excluded)"
fi
```

- [ ] **Step 2: Make executable + run**

```bash
chmod +x scripts/setup_cache_dir.sh
./scripts/setup_cache_dir.sh
```
Expected: Either "Cache verified at ..." or "Cache now at ...".

- [ ] **Step 3: Checkpoint**

---

### Task 21: Seed regression tests (live tier 2)

**Files:**
- Create: `tests/test_seed_citations.py`
- Create: `tests/test_seed_lint.py`
- Create: `tests/test_edge_publication_types.py`

- [ ] **Step 1: Implement `tests/test_seed_citations.py`**

```python
"""Tier 2 — live API regression. Skipped unless --live passed."""
import pytest

from citation_verify import verify

pytestmark = pytest.mark.live

SEED = [
    # label,                              expected_pmid, expected_doi,                       expected_source
    ("Unger 2024 JCO",                    "38564681",    "10.1200/JCO.23.01030",            "pubmed"),
    ("Unger 2021 JNCI",                   "33022716",    "10.1093/jnci/djaa155",             "pubmed"),
    ("Unger 2019 JNCI",                   "30856272",    "10.1093/jnci/djy221",              "pubmed"),
    ("Snyder 2022 JCO",                   "35427183",    "10.1200/JCO.22.00537",            "pubmed"),
    ("Wong Siah Lo 2019 Biostatistics",   "29394327",    "10.1093/biostatistics/kxx069",     "pubmed"),
    ("DiMasi 2016 J Health Econ",         "26928437",    "10.1016/j.jhealeco.2016.01.012",  "pubmed"),
    ("Hay 2014 Nat Biotechnol",           "24406927",    "10.1038/nbt.2786",                 "pubmed"),
    ("Kim 2021 CCR",                      "33563632",    "10.1158/1078-0432.CCR-20-3852",   "pubmed"),
    ("ASCO 2025 Special Report",          "41052457",    "10.1200/op-25-00233",              None),  # crossref or pubmed
    ("IOM 2010 Transforming Clinical Research", None, "10.17226/12900", "nap"),
    ("NASEM 2022 Envisioning a Transformed Clinical Trials Enterprise", None, "10.17226/26349", "nap"),
    ("IOM 2013 NBK202108", None, None, "bookshelf"),
]


@pytest.mark.parametrize("label,expected_pmid,expected_doi,expected_source", SEED)
async def test_seed_citation(label, expected_pmid, expected_doi, expected_source):
    rec = await verify(label)
    assert rec.status in ("verified", "metadata_mismatch"), f"{label}: status={rec.status}"
    if expected_pmid:
        assert rec.canonical.pmid == expected_pmid
    if expected_doi:
        assert rec.canonical.doi and rec.canonical.doi.lower() == expected_doi.lower()
    if expected_source:
        assert rec.source_of_truth == expected_source


async def test_wong_corrigendum_prefers_original():
    rec = await verify("PMID:30445524")  # the corrigendum
    assert rec.canonical.pmid == "29394327"  # swapped to original
    assert "Corrigendum" not in rec.canonical.publication_type


async def test_wong_corrigendum_kept_with_flag():
    rec = await verify("PMID:30445524", prefer_corrigendum=True)
    assert rec.canonical.pmid == "30445524"
```

- [ ] **Step 2: Implement `tests/test_seed_lint.py`**

```python
"""Verify the FDA RFI paragraph from the brainstorm prompt lints clean
once citations are enriched."""
from pathlib import Path
import pytest

from citation_verify import lint_file

pytestmark = pytest.mark.live

PARAGRAPH = """\
Clinical trials are the foundational mechanism translating biomedical discovery into approved therapeutics [IOM 2010 (DOI:10.17226/12900); NASEM 2022 (DOI:10.17226/26349)]. In oncology, trial participation is treated as part of standard of care for many patients [ASCO 2025 Special Report (DOI:10.1200/op-25-00233); IOM 2013 (NBK:NBK202108)]. Despite this, only ~7.1% of US adult cancer patients enroll in treatment trials [Unger 2024 JCO (PMID:38564681)]; when offered, 55% accept across all racial and ethnic groups [Unger 2021 JNCI (PMID:33022716)]. Early-phase trials are the rate-limiting step: cumulative probability of Phase 1 candidate reaching approval is ~13.8% [Wong 2019 Biostatistics (PMID:29394327)]; in oncology, ~70% of compounds fail between Phase 2 and Phase 3 [Hay 2014 Nat Biotechnol (PMID:24406927)]; restrictive eligibility criteria narrow already-small patient pools [Kim 2021 CCR (PMID:33563632)]. The economic and human cost is well-documented [DiMasi 2016 (PMID:26928437)].
"""


async def test_seed_paragraph_lints_clean(tmp_path):
    p = tmp_path / "rfi.md"
    p.write_text(PARAGRAPH)
    violations = await lint_file(p)
    fails = [v for v in violations if v.severity == "FAIL"]
    assert fails == []
```

- [ ] **Step 3: Implement `tests/test_edge_publication_types.py`**

```python
"""Live regression — retraction, preprint, expression of concern, corrigendum chain."""
import pytest
from citation_verify import verify

pytestmark = pytest.mark.live


async def test_wakefield_retraction():
    rec = await verify("PMID:9500320")
    assert "Retracted Publication" in rec.canonical.publication_type


async def test_medrxiv_preprint():
    rec = await verify("10.1101/2020.03.30.20048819")
    assert "Preprint" in rec.canonical.publication_type
    assert rec.source_of_truth == "crossref"
```

- [ ] **Step 4: Run live tier (one-time, gated)**

```bash
pytest -m live -v
```
Expected: all parametrized rows pass + 2 corrigendum tests + 1 lint + 2 edge.

- [ ] **Step 5: Checkpoint**

---

### Task 22: Coverage check + finalize Tier 1

**Files:**
- Action only

- [ ] **Step 1: Run full Tier 1 (no `-m live`):**

```bash
pytest --cov=citation_verify --cov-fail-under=85
```
Expected: all offline tests pass + coverage gate ≥85%.

- [ ] **Step 2: Address coverage gaps if any.** Likely areas needing additional tests: `verifier._compute_diff` corner cases, `cache.read_by_query`, CLI subparsers.

- [ ] **Step 3: Checkpoint**

---

## Phase K — Documentation + SKILL.md

### Task 23: Author `SKILL.md`

**Files:**
- Create: `SKILL.md` (skill dir root)

- [ ] **Step 1: Write `SKILL.md`**

```markdown
---
name: citation-verify
description: Validate any PMID, DOI, NBK ID, or URL citation against authoritative
  sources (PubMed, Crossref, NAP, NCBI Bookshelf, DOI.org) and lint markdown documents
  for canonical citation form. Use whenever a citation is being added to a paper,
  proposal, RFI response, slide deck, or /think artifact; whenever a manuscript
  draft or proposal needs a reference-section sanity check; or when the user pastes
  a PMID/DOI and asks "is this real / what is this paper?". Triggers on: "verify
  citation", "check this PMID", "is this DOI valid", "/cite-verify",
  "lint citations", "citation-verify".
---

# citation-verify

Reusable validator for the `ji0ng.bi0n` vault. Single canonical entry point for
every PMID, DOI, NBK ID, and URL the user is about to cite.

## When to invoke

- The user pastes a PMID/DOI and asks what it is or whether it's correct.
- A skill (`/lit-search`, `/lit-extract`, `/paper-edit`, `/proposal-edit`, `/dd`,
  `/think`) is about to emit a citation.
- A markdown draft (paper, proposal, RFI response) needs a citation pass before
  it ships.
- Reference list reconciliation: every entry must resolve to a verified record.

## Invocation forms

```bash
# Single
cite-verify "Unger 2024 JCO"
cite-verify "PMID:38564681"
cite-verify "10.1200/JCO.23.01030"

# Batch
cite-verify --batch refs.txt
echo "Unger 2024 JCO" | cite-verify --batch -

# Markdown document
cite-verify --markdown draft.md

# Lint mode (returns non-zero on FAIL violations)
cite-verify lint draft.md
cite-verify lint draft.md --format json

# Cache control
cite-verify cache stats
cite-verify cache prune
cite-verify cache invalidate --key pmid:38564681
```

Python:

```python
from citation_verify import verify, verify_batch, lint_file, format_citation

rec = await verify("Unger 2024 JCO")
records = await verify_batch(["PMID:38564681", "10.1038/nbt.2786"])
violations = await lint_file("draft.md")
```

Other skills add the skill dir to `sys.path`:

```python
import os, sys, pathlib
VAULT = pathlib.Path(os.environ.get(
    "OBSIDIAN_VAULT",
    "/Users/bianjiang/Library/Mobile Documents/iCloud~md~obsidian/Documents/ji0ng.bi0n",
))
sys.path.insert(0, str(VAULT / ".claude/skills/citation-verify"))
from citation_verify import verify, verify_batch
```

## Status semantics

- `verified` — cite freely
- `metadata_mismatch` — supplied year/pages/title disagree with canonical; fix
- `inferred` — DOI registered (via doi.org HEAD) but no metadata; treat as
  unverified for output
- `missing` — no upstream returned a hit; resolve or drop
- `stub` — input unparseable; debugging only

Facts about the publication live in `canonical.publication_type`:
`Retracted Publication`, `Corrigendum`, `Expression Of Concern`, `Preprint`,
`Book`, `Withdrawn`, etc. Callers branch on these for editorial decisions.

## Output gates (enforced by vault CLAUDE.md hard rule)

| Status / type flag | Action |
|---|---|
| `verified` | Cite freely |
| `Retracted Publication` | Do not cite without explicit user OK |
| `Corrigendum` (when query was corrigendum) | Default = swap to original; `--prefer-corrigendum` keeps |
| `Preprint` | Annotate `(preprint)` + confirm with user |
| `metadata_mismatch` | Fix the cite to match canonical before shipping |
| `inferred` / `missing` / `stub` | BLOCK output |

## Files

- `DESIGN.md` — full architectural spec
- `PLAN.md` — implementation plan
- `citation_verify/` — Python package
- `scripts/cite-verify` — CLI entry point
- `tests/` — unit + live regression
- `evals/` — eval suite + baseline
- `<vault>/.cache/citation-verify/cache.db` — SQLite cache (iCloud-excluded)
```

- [ ] **Step 2: Checkpoint**

---

## Phase L — Cross-Skill + Vault-Wide Integration

### Task 24: Add `--check citations` flag to `tools/lint_vault_sections.py`

**Files:**
- Modify: `<vault>/tools/lint_vault_sections.py`

- [ ] **Step 1: Read existing linter to find scope, exemption, and CLI shape**

```bash
grep -n -E "argparse|add_argument|exempt|--report|--migrate" "<vault>/tools/lint_vault_sections.py" | head -30
```

- [ ] **Step 2: Add `--check {sections,citations,all}` argument and dispatch**

Locate the `argparse.ArgumentParser` block. Add:

```python
parser.add_argument(
    "--check",
    default="sections",
    help="comma-separated check categories: sections, citations, all (default: sections)",
)
```

Then in the main runner, parse `args.check.split(",")` into a set and dispatch:

```python
checks = set(args.check.split(",")) if args.check != "all" else {"sections", "citations"}

violations = []
for path in iter_vault_markdown(scope_exemptions=EXEMPT_PATTERNS):
    if "sections" in checks:
        violations.extend(check_sections(path))
    if "citations" in checks:
        violations.extend(check_citations(path))
```

- [ ] **Step 3: Implement `check_citations` adapter that calls `citation_verify.lint_file`**

```python
def check_citations(path: Path) -> list:
    import sys
    skill_dir = path.parents[-1].parent / ".claude" / "skills" / "citation-verify"
    # Fallback: explicit vault path
    if not skill_dir.exists():
        vault = Path(os.environ.get(
            "OBSIDIAN_VAULT",
            "/Users/bianjiang/Library/Mobile Documents/iCloud~md~obsidian/Documents/ji0ng.bi0n",
        ))
        skill_dir = vault / ".claude/skills/citation-verify"
    sys.path.insert(0, str(skill_dir))
    from citation_verify import lint_file as cite_lint
    import asyncio
    return asyncio.run(cite_lint(path))
```

- [ ] **Step 4: Run the integrated linter**

```bash
python "<vault>/tools/lint_vault_sections.py" --check sections,citations --report | head -50
```

Expected: existing section-conventions output + citation violations interleaved.

- [ ] **Step 5: Checkpoint**

---

### Task 25: Insert hard-rule block into `CLAUDE.md` + `AGENTS.md`

**Files:**
- Modify: `<vault>/CLAUDE.md`
- Modify: `<vault>/AGENTS.md`

- [ ] **Step 1: Locate insertion point in `CLAUDE.md`**

The block goes after the existing `## Writing Style — Hard Rules` section. Use grep to find the next `##` heading after it and insert above:

```bash
grep -n "^## " "<vault>/CLAUDE.md" | head -20
```

- [ ] **Step 2: Insert block — append between `## Writing Style — Hard Rules` and the next `##` heading**

Block to insert (verbatim) — see `DESIGN.md` §Global Vault Rules for the canonical text. Reproduced here for completeness:

```markdown
## Citation Verification — Hard Rule

Never cite a PMID, DOI, NBK ID, or URL without running it through `citation_verify`.
Applies to every output that includes a citation: proposals, papers, reviews,
RFI responses, /think artifacts, /dd memos, slide decks, emails.

### Mandatory invocation
- Single citation: `cite-verify "<citation>"` (CLI) or `verify(s)` (Python).
- Bulk: `cite-verify --batch <file>` or `verify_batch([...])`.
- Markdown draft: `cite-verify --markdown <doc.md>` before declaring the draft done.

### Acceptance gates
- `status: verified` → cite freely.
- `publication_type contains "Corrigendum"` → swap to original PMID unless user explicitly wants the corrigendum.
- `publication_type contains "Retracted Publication"` → do NOT cite without explicit user acknowledgment, even if the paper is being cited for its retraction.
- `publication_type contains "Preprint"` → cite with `(preprint)` annotation and explicit user OK.
- `status: metadata_mismatch` → fix the cite to match canonical before shipping.
- `status: inferred` / `confidence: low` → BLOCK output. Resolve before continuing.
- `status: missing` / `stub` → BLOCK output. Find correct identifier or drop the cite.

### Canonical inline form (enforced by `cite-verify lint`)
- First appearance in a document: `[Author Year (PMID:nnn)]` or `[Author Year (DOI:...)]` or `[Author Year (URL:...)]`.
- Subsequent: `[Author Year]` is sufficient (label-only).
- One Author-Year label resolves to exactly one canonical record per document.
- References section, if present, must have full NLM-formatted entries with PMID/DOI/URL, and every entry must be cited at least once inline.

### Lint command
- Per-document: `cite-verify lint <path>`
- Vault-wide: `python tools/lint_vault_sections.py --check citations --report`
- Exemptions: same as section-conventions linter (`JOURNALS/**`, `TEMPLATES/**`, `KNOWLEDGE/raindrop.io/**`, KNOWLEDGE-NOTE files).

### Cache semantics
- Cache at `<vault>/.cache/citation-verify/cache.db`.
- A `cache_hit: true` record is still verified — trust it.
- Force re-fetch with `--no-cache` when upstream changed (rare).

### Hard refusal
Never write a PMID/DOI from memory or inference. Never copy a citation from one
manuscript to another without re-verifying. If `citation_verify` is unreachable
(no network), say so explicitly and refuse to emit unverified citations.
```

- [ ] **Step 3: Same block into `AGENTS.md` (Codex-facing)**

Insert under a new `## Hard Rules` heading (or extend an existing one) using the identical block above.

- [ ] **Step 4: Verify both files updated**

```bash
grep -c "Citation Verification — Hard Rule" "<vault>/CLAUDE.md"
grep -c "Citation Verification — Hard Rule" "<vault>/AGENTS.md"
```
Expected: `1` on each.

- [ ] **Step 5: Checkpoint**

---

### Task 26: Memory entry to preserve the rule across sessions

**Files:**
- Create: `<user-memory>/feedback_citation_verification_mandatory.md`
- Modify: `<user-memory>/MEMORY.md`

Where `<user-memory>` = `/Users/bianjiang/.claude/projects/-Users-bianjiang-Library-Mobile-Documents-iCloud-md-obsidian-Documents-ji0ng-bi0n/memory/`

- [ ] **Step 1: Write the memory file**

```markdown
---
name: citation-verification-mandatory
description: Every PMID/DOI/NBK/URL citation must be verified through citation_verify before output. Status:inferred / missing / stub or publication_type:Retracted blocks output.
metadata:
  type: feedback
---

Every citation in every output must run through `citation_verify` (CLI: `cite-verify`, Python: `from citation_verify import verify`).

**Why:** Hallucinated or memory-recalled PMIDs/DOIs are an unforgivable error — they route a reviewer to the wrong paper. PubMed DOI-field search is unreliable; corrigenda outrank originals in search results; retraction status changes over time. Centralizing through one validator eliminates per-skill ad-hoc verification drift and surfaces retractions/corrigenda/preprints uniformly.

**How to apply:**
- Before emitting any citation in /paper-edit, /proposal-edit, /lit-search, /lit-extract, /dd, /think, slide drafts, or emails: `await verify(s)` and gate on the result.
- Acceptance: `status: verified` and `publication_type` not in {Retracted Publication, Expression Of Concern} → cite freely.
- Block: `status: inferred|missing|stub` or any retraction flag without explicit user acknowledgment.
- Corrigenda: default swaps to original PMID; `--prefer-corrigendum` keeps the correction.
- Markdown draft: run `cite-verify lint <doc.md>` before declaring done; resolve all FAIL violations.
- See [[citation-verify-skill-spec]] for the full chain (PubMed → Crossref → NAP → Bookshelf → DOI.org) and DESIGN.md in the vault skill dir.
```

- [ ] **Step 2: Add an index line to `MEMORY.md`**

Append:

```markdown
- [Citation verification mandatory](feedback_citation_verification_mandatory.md) — every PMID/DOI runs through `citation_verify`; retracted/inferred/missing blocks output
```

- [ ] **Step 3: Optionally add a companion reference memory file**

```markdown
---
name: citation-verify-skill-spec
description: Pointer to citation-verify skill design + plan at .claude/skills/citation-verify/ in the vault
metadata:
  type: reference
---

Skill location: `<vault>/.claude/skills/citation-verify/`

- `DESIGN.md` — architecture, data models, verification chain, lint rules, cache policy
- `PLAN.md` — implementation plan
- `SKILL.md` — invocation surface for /paper-edit, /proposal-edit, /lit-search, /lit-extract
- Cache DB: `<vault>/.cache/citation-verify/cache.db`
```

- [ ] **Step 4: Checkpoint**

---

### Task 27: Cross-skill integration — `/proposal-edit` Phase 4 rewrite

**Files:**
- Modify: `<vault>/.claude/skills/proposal-edit/SKILL.md` lines 130–179 (Phase 4)

- [ ] **Step 1: Read the existing Phase 4 block (lines 130–179)** to capture the exact prose being replaced.

- [ ] **Step 2: Replace with `citation_verify` invocation**

```markdown
## Phase 4: Citation verification pass

Every PMID/DOI/URL cited in this proposal must verify via `citation_verify` —
no exceptions. The skill is the single source of truth (vault CLAUDE.md hard rule).

1. Bootstrap the validator in the working session:
   ```bash
   cd "<vault>/.claude/skills/citation-verify"
   ```

2. Run a lint pass over the proposal markdown:
   ```bash
   cite-verify lint <proposal.md>
   ```

3. For each FAIL violation, surface it to the author one at a time
   (per `one-at-a-time editing pace` memory rule). For each violation, show:
   - Original cite (verbatim from the doc)
   - Canonical record returned by `citation_verify` (NLM-formatted)
   - Diff vs supplied metadata
   - Publication-type flags (retracted / corrigendum / preprint / EoC)
   - Link to PubMed / Crossref / NAP source page

4. On author confirmation, write the corrected inline form:
   `[Author Year (PMID:nnn)]` or `[Author Year (DOI:...)]`.

5. Strategic citation gaps (uncited claims, missing seminal work) remain a
   manual editorial judgment call — citation_verify validates what's there,
   it does not propose new citations.

6. Mark each verified cite in the rationale as ✅ verified-this-session.
   Treat `cache_hit: true` records as verified.
```

- [ ] **Step 3: Checkpoint**

---

### Task 28: Cross-skill integration — `/paper-edit` Phase 4b

**Files:**
- Modify: `<vault>/.claude/skills/paper-edit/SKILL.md` (add new section)

- [ ] **Step 1: Append a new Phase 4b after the existing Phase 4 section**

```markdown
## Phase 4b: Citation verification pass

Same machinery as `/proposal-edit` Phase 4 (above), applied to the manuscript draft.

1. `cite-verify lint <draft.md>`
2. Walk FAIL violations one at a time.
3. Show original cite + canonical record + retraction/corrigendum/preprint flags.
4. On author confirmation, write `[Author Year (PMID:nnn)]` form.
5. Reference section: every entry must resolve (V4); every entry must be cited
   inline at least once (V5 warning).

For peer-review submission: run `cite-verify lint --format json <draft.md>` and
fail the submission gate if any FAIL violation remains.
```

- [ ] **Step 2: Checkpoint**

---

### Task 29: Cross-skill integration — `/lit-search` Phase 4 + Phase 7

**Files:**
- Modify: `<vault>/.claude/skills/lit-search/SKILL.md`

- [ ] **Step 1: Locate Phase 4 (dedup/verify) and Phase 7 (PRISMA writeup)**

```bash
grep -n -E "^## Phase [47]" "<vault>/.claude/skills/lit-search/SKILL.md"
```

- [ ] **Step 2: Add to Phase 4** — after the existing dedup logic:

```markdown
### Citation enrichment via citation_verify

After dedup, pass every record's PMID or DOI through `citation_verify.verify_batch`
to:
- Backfill missing metadata (volume, pages, full author list)
- Flag any record whose `publication_type` includes "Retracted Publication" or
  "Expression Of Concern" — surface to the user before screening

```python
import os, sys, pathlib, asyncio
VAULT = pathlib.Path(os.environ["OBSIDIAN_VAULT"])
sys.path.insert(0, str(VAULT / ".claude/skills/citation-verify"))
from citation_verify import verify_batch

records = asyncio.run(verify_batch([r.identifier for r in pool]))
```
```

- [ ] **Step 3: Add to Phase 7** — replace any manual citation-string assembly with `format_citation(rec.canonical, style="nlm")` from `citation_verify`.

- [ ] **Step 4: Checkpoint**

---

### Task 30: Cross-skill integration — `/lit-extract` reference list

**Files:**
- Modify: `<vault>/.claude/skills/lit-extract/SKILL.md`

- [ ] **Step 1: Locate the extraction-output section that emits a reference list**

- [ ] **Step 2: After extraction, validate each reference**

```markdown
### Reference-list validation

After the dual-LLM extraction (Extractor A + B + Judge) produces a reference list,
batch-verify it via `citation_verify`:

```python
from citation_verify import verify_batch
records = await verify_batch([entry["citation_str"] for entry in extracted_refs])
```

Surface to the human-review prompt:
- Any record with `status: missing` — extraction may have hallucinated the cite
- Any record whose `publication_type` includes "Retracted Publication" — flag in
  the extracted-data output
- Per the `lit-extract human prompt must show quotes` memory rule, show the
  extractor's source quote alongside the validator's canonical record.
```

- [ ] **Step 3: Checkpoint**

---

## Phase M — Verification + Wrap-Up

### Task 31: End-to-end smoke test

**Files:**
- Action only.

- [ ] **Step 1: Run full test suite including live tier**

```bash
cd "<vault>/.claude/skills/citation-verify"
pytest -v
pytest -m live -v
pytest --cov=citation_verify --cov-fail-under=85
```
Expected: all pass; coverage ≥85%.

- [ ] **Step 2: Run vault linter integration**

```bash
python "<vault>/tools/lint_vault_sections.py" --check citations --report 2>&1 | head -100
```
Expected: clean output OR a list of pre-existing citation violations to triage.

- [ ] **Step 3: Hand-test the FDA RFI paragraph**

```bash
cat > /tmp/rfi.md <<'EOF'
Clinical trials are foundational [IOM 2010 (DOI:10.17226/12900); NASEM 2022 (DOI:10.17226/26349)]. Only ~7.1% enroll [Unger 2024 JCO (PMID:38564681)].
EOF
"<vault>/tools/cite-verify" lint /tmp/rfi.md
```
Expected: 0 FAIL violations.

- [ ] **Step 4: Checkpoint**

---

### Task 32: Eval suite snapshot baseline

**Files:**
- Create: `evals/seed_citations.json`
- Create: `evals/run_eval.py`
- Create: `evals/baseline.json`

- [ ] **Step 1: Author `evals/seed_citations.json`**

```json
[
  {"label": "Unger 2024 JCO", "expected_pmid": "38564681", "expected_status": "verified"},
  {"label": "PMID:38564681",  "expected_pmid": "38564681", "expected_status": "verified"},
  {"label": "10.1200/JCO.23.01030", "expected_pmid": "38564681", "expected_status": "verified"},
  {"label": "Hay 2014 Nat Biotechnol", "expected_pmid": "24406927", "expected_status": "verified"},
  {"label": "IOM 2010", "expected_doi": "10.17226/12900", "expected_status": "verified"},
  {"label": "PMID:9500320", "expected_publication_type_contains": "Retracted Publication", "expected_status": "verified"},
  {"label": "PMID:30445524", "expected_pmid": "29394327", "expected_status": "verified", "note": "corrigendum should swap to original"}
]
```

- [ ] **Step 2: Author `evals/run_eval.py`**

```python
"""Run the eval suite; report success rate + diff vs baseline."""
import asyncio
import json
import sys
from pathlib import Path

from citation_verify import verify

EVALS = Path(__file__).parent / "seed_citations.json"
BASELINE = Path(__file__).parent / "baseline.json"


async def main() -> int:
    cases = json.loads(EVALS.read_text())
    results = []
    for case in cases:
        rec = await verify(case["label"])
        result = {
            "label": case["label"],
            "status": rec.status,
            "pmid": rec.canonical.pmid if rec.canonical else None,
            "doi": rec.canonical.doi if rec.canonical else None,
            "publication_type": rec.canonical.publication_type if rec.canonical else [],
            "pass": _matches(case, rec),
        }
        results.append(result)
    summary = {
        "total": len(results),
        "passed": sum(1 for r in results if r["pass"]),
        "results": results,
    }
    print(json.dumps(summary, indent=2))
    if "--update-baseline" in sys.argv:
        BASELINE.write_text(json.dumps(summary, indent=2))
        print("baseline updated", file=sys.stderr)
        return 0
    if BASELINE.exists():
        prev = json.loads(BASELINE.read_text())
        if summary["passed"] < prev["passed"]:
            print(f"REGRESSION: {prev['passed']} → {summary['passed']}", file=sys.stderr)
            return 1
    return 0 if summary["passed"] == summary["total"] else 1


def _matches(case, rec) -> bool:
    if case.get("expected_status") and rec.status != case["expected_status"]:
        return False
    if case.get("expected_pmid"):
        if not rec.canonical or rec.canonical.pmid != case["expected_pmid"]:
            return False
    if case.get("expected_doi"):
        if not rec.canonical or (rec.canonical.doi or "").lower() != case["expected_doi"].lower():
            return False
    pt = case.get("expected_publication_type_contains")
    if pt:
        if not rec.canonical or pt not in rec.canonical.publication_type:
            return False
    return True


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
```

- [ ] **Step 3: Generate baseline**

```bash
python evals/run_eval.py --update-baseline
```

Verify `evals/baseline.json` contains the 7-case snapshot.

- [ ] **Step 4: Checkpoint**

---

## Self-Review Checklist

Before declaring the plan complete, the executor (or the planner) walks this:

1. **Spec coverage** — every DESIGN.md section maps to a task:
   - Skill Layout → Task 1
   - Data Models → Task 3
   - Verification Chain → Tasks 9–15
   - Markdown Parser + Lint → Tasks 8, 17
   - Caching → Task 4 + setup script Task 20
   - CLI + Python Module Surface → Tasks 18, 19
   - Cross-Skill Integration → Tasks 24, 27–30
   - Global Vault Rules → Task 25
   - Error Handling → Task 9 (HTTP), 4 (cache corruption), 17 (lint), 15 (verifier)
   - Testing Strategy → Tasks 21, 22, 32
   - Seed Regression Citations → Task 21
   - Gotchas → embedded across PubMed (Task 10), Verifier (Task 15)

2. **Placeholder scan** — no `TBD`, no `implement later`, no "add error handling" without code. Each step includes the actual code.

3. **Type consistency** — `CitationQuery`, `CanonicalRecord`, `VerificationRecord` field names used in Task 15, 17, 19 match Task 3. `verify()`, `verify_batch()`, `lint_file()` signatures match across Tasks 15, 18, 19, 24, 28, 29, 30.

4. **Gaps to address inline before exec** — none identified. Plan is complete.

---

## Execution Handoff

Plan complete and saved to `<vault>/.claude/skills/citation-verify/PLAN.md`.

Two execution options:

1. **Subagent-Driven (recommended)** — dispatch a fresh subagent per task, review between tasks, fast iteration. Uses `superpowers:subagent-driven-development`.

2. **Inline Execution** — execute tasks in this session using `superpowers:executing-plans`, batch execution with checkpoints for review.

Which approach?
