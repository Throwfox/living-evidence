"""Orchestrate the verification fallback chain with cache, rate limit,
and per-key in-flight deduplication."""
from __future__ import annotations

import asyncio
import logging
import unicodedata
from datetime import datetime, UTC
from pathlib import Path
from typing import Optional

from citation_verify.cache import CitationCache
from citation_verify.models import (
    CanonicalRecord, CitationQuery, VerificationRecord,
)
from citation_verify.sources import bookshelf, crossref, doi_org, nap, pubmed

log = logging.getLogger("citation_verify.verifier")


class _InflightOutcome:
    """Stored result or exception from an in-flight chain run."""
    __slots__ = ("record", "exception")

    def __init__(
        self,
        record: Optional[VerificationRecord] = None,
        exception: Optional[BaseException] = None,
    ):
        self.record = record
        self.exception = exception


def _cache_key_for_query(q: CitationQuery) -> str:
    if q.hints.get("pmid"):
        suffix = ":corr" if q.prefer_corrigendum else ""
        return f"pmid:{q.hints['pmid']}{suffix}"
    if q.hints.get("doi"):
        return f"doi:{q.hints['doi'].lower()}"
    if q.hints.get("nbk_id"):
        return f"nbk:{q.hints['nbk_id']}"
    if q.hints.get("isbn"):
        return f"isbn:{q.hints['isbn']}"
    return f"raw:{CitationCache.query_hash(q.raw)[:16]}"


def _normalize_title(s: str) -> str:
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
        # Codex Q5 hotfix: use NLM journal abbreviation table to suppress
        # benign abbreviation-vs-full-name mismatches.
        from citation_verify.journals import journals_equivalent
        if not journals_equivalent(hints["journal"], canonical.journal):
            # Fall back to first-word check for journals not in the table.
            sup_first = hints["journal"].lower().strip().split()[0] if hints["journal"].strip() else ""
            can_first = canonical.journal.lower().strip().split()[0] if canonical.journal.strip() else ""
            if sup_first and can_first and sup_first != can_first:
                diff["journal"] = {"supplied": hints["journal"], "canonical": canonical.journal}
    if hints.get("title") and canonical.title:
        if _normalize_title(hints["title"]) != _normalize_title(canonical.title):
            diff["title"] = {"supplied": hints["title"], "canonical": canonical.title}
    return diff or None


def _cache_hit_allowed(query: CitationQuery, record: VerificationRecord) -> bool:
    if query.prefer_corrigendum or record.canonical is None:
        return True
    query_pmid = query.hints.get("pmid")
    if not query_pmid or record.canonical.pmid != query_pmid:
        return True
    publication_types = set(record.canonical.publication_type or [])
    correction_types = {"Corrigendum", "Erratum", "Published Erratum"}
    return publication_types.isdisjoint(correction_types)


class Verifier:
    def __init__(self, cache_dir: Path):
        self.cache = CitationCache(Path(cache_dir) / "cache.db")
        self._cache_inited = False
        self._cache_init_lock = asyncio.Lock()
        self._inflight: dict[str, asyncio.Event] = {}
        self._inflight_results: dict[str, _InflightOutcome] = {}
        self._inflight_lock = asyncio.Lock()

    async def _init_cache(self) -> None:
        if not self._cache_inited:
            async with self._cache_init_lock:
                if not self._cache_inited:
                    await self.cache.init()
                    self._cache_inited = True

    async def verify(self, query: CitationQuery) -> VerificationRecord:
        await self._init_cache()
        key = _cache_key_for_query(query)

        cached = await self.cache.read(key)
        if cached is not None and _cache_hit_allowed(query, cached):
            cached.query = query
            cached.source_of_truth = "cache"
            return cached
        cached = await self.cache.read_by_query(
            query.raw,
            prefer_corrigendum=query.prefer_corrigendum,
        )
        if cached is not None and _cache_hit_allowed(query, cached):
            cached.query = query
            cached.source_of_truth = "cache"
            return cached

        # Serialize inflight registration to prevent TOCTOU race.
        async with self._inflight_lock:
            if key in self._inflight:
                event = self._inflight[key]
                waiter = True
            else:
                event = asyncio.Event()
                self._inflight[key] = event
                waiter = False

        if waiter:
            await event.wait()
            outcome = self._inflight_results.get(key)
            if outcome is not None:
                if outcome.exception is not None:
                    raise outcome.exception
                return outcome.record.model_copy(update={"query": query})
            # Outcome already cleaned up — try cache (success path) or re-run
            cached = await self.cache.read(key)
            if cached is not None and _cache_hit_allowed(query, cached):
                cached.query = query
                cached.source_of_truth = "cache"
                return cached
            cached = await self.cache.read_by_query(
                query.raw,
                prefer_corrigendum=query.prefer_corrigendum,
            )
            if cached is not None and _cache_hit_allowed(query, cached):
                cached.query = query
                cached.source_of_truth = "cache"
                return cached
            # Safety fallback: run chain again (should be rare — missing/stub leader)
            return await self._run_chain(query)

        # Leader path
        try:
            record = await self._run_chain(query)
            self._inflight_results[key] = _InflightOutcome(record=record)
            if record.status not in ("missing", "stub"):
                await self.cache.write(record)
            return record
        except Exception as exc:
            self._inflight_results[key] = _InflightOutcome(exception=exc)
            raise
        finally:
            event.set()
            async with self._inflight_lock:
                self._inflight.pop(key, None)
            # Defer outcome cleanup one iteration so late awaiters can read it
            async def _cleanup(k: str = key) -> None:
                await asyncio.sleep(0)
                self._inflight_results.pop(k, None)
            asyncio.create_task(_cleanup())

    async def _run_chain(self, query: CitationQuery) -> VerificationRecord:
        canonical: Optional[CanonicalRecord] = None
        source_of_truth = None
        warnings: list[str] = []

        chain = self._chain_for(query)

        for name, module in chain:
            try:
                canonical = await module.lookup(query)
            except Exception as e:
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

    @staticmethod
    def _chain_for(query: CitationQuery) -> list:
        """Codex Q4 hotfix: route DOI prefix → most-likely source first to avoid
        Crossref title-search false-positives. Falls back to full chain otherwise."""
        doi = (query.hints.get("doi") or "").lower()
        nbk_id = query.hints.get("nbk_id")
        isbn = query.hints.get("isbn")

        full = [
            ("pubmed", pubmed),
            ("crossref", crossref),
            ("nap", nap),
            ("bookshelf", bookshelf),
            ("doi_org", doi_org),
        ]

        # NAP DOI prefix → try NAP first, then doi_org. Skip pubmed/crossref
        # because NAP DOIs never appear in PubMed and Crossref title-only
        # searches return wrong records (Codex Q4 finding).
        if doi.startswith("10.17226/"):
            return [
                ("nap", nap),
                ("doi_org", doi_org),
            ]

        # NBK ID or ISBN present → bookshelf first
        if nbk_id or isbn:
            return [
                ("bookshelf", bookshelf),
                ("nap", nap),
                ("doi_org", doi_org),
            ]

        return full

    async def verify_batch(self, queries: list[CitationQuery]) -> list[VerificationRecord]:
        return await asyncio.gather(*[self.verify(q) for q in queries])
