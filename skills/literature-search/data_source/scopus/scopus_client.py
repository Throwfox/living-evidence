#!/usr/bin/env python3
"""
scopus_client.py — Search Elsevier Scopus API and output common record format.

Docs: https://dev.elsevier.com/documentation/ScopusSearchAPI.wadl

Usage:
    python scopus_client.py --query "TITLE-ABS-KEY(...)" --max-results 500 --output records.json

Environment:
    SCOPUS_API_KEY   — required
    SCOPUS_INSTTOKEN — optional; institutional token for enhanced access
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from dataclasses import asdict, dataclass
from typing import Any

import httpx

_BASE_URL = "https://api.elsevier.com/content/search/scopus"


@dataclass
class ScopusHit:
    scopus_id: str
    title: str
    authors: list[str]
    year: int | None
    journal: str
    doi: str | None
    abstract: str | None


class ScopusClient:
    def __init__(
        self,
        api_key: str,
        *,
        inst_token: str | None = None,
        timeout: float = 30.0,
    ):
        if not api_key:
            raise ValueError("Scopus API key is required")
        headers = {
            "X-ELS-APIKey": api_key,
            "Accept": "application/json",
        }
        if inst_token:
            headers["X-ELS-Insttoken"] = inst_token
        self._client = httpx.AsyncClient(timeout=timeout, headers=headers)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> ScopusClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def count(self, query: str) -> int:
        params: dict[str, Any] = {"query": query, "count": 0}
        r = await self._client.get(_BASE_URL, params=params)
        r.raise_for_status()
        return int(r.json().get("search-results", {}).get("opensearch:totalResults", 0))

    async def search(self, query: str, *, max_results: int = 500) -> list[ScopusHit]:
        hits: list[ScopusHit] = []
        start = 0
        page_size = min(25, max_results)
        while len(hits) < max_results:
            params: dict[str, Any] = {
                "query": query,
                "count": page_size,
                "start": start,
                "view": "STANDARD",
            }
            r = await self._client.get(_BASE_URL, params=params)
            r.raise_for_status()
            entries = r.json().get("search-results", {}).get("entry", []) or []
            if not entries:
                break
            for e in entries:
                hits.append(_parse_entry(e))
                if len(hits) >= max_results:
                    break
            start += page_size
        return hits


def _parse_entry(e: dict[str, Any]) -> ScopusHit:
    authors: list[str] = []
    for a in e.get("author", []) or []:
        name = a.get("authname") or ""
        if name:
            authors.append(name)
    year = None
    cover_date = e.get("prism:coverDate") or ""
    if cover_date[:4].isdigit():
        year = int(cover_date[:4])
    return ScopusHit(
        scopus_id=e.get("dc:identifier", "").removeprefix("SCOPUS_ID:"),
        title=e.get("dc:title", ""),
        authors=authors,
        year=year,
        journal=e.get("prism:publicationName", ""),
        doi=e.get("prism:doi"),
        abstract=e.get("dc:description"),
    )


def _to_common(hit: ScopusHit) -> dict:
    return {
        "paper_id": f"SCOPUS:{hit.scopus_id}",
        "title": hit.title,
        "abstract": hit.abstract,
        "authors": hit.authors,
        "year": hit.year,
        "journal": hit.journal,
        "doi": hit.doi,
        "source": "scopus",
        "round": 1,
    }


async def _run(query: str, max_results: int, output: str) -> None:
    api_key = os.environ.get("SCOPUS_API_KEY", "")
    if not api_key:
        print("ERROR: SCOPUS_API_KEY not set.", file=sys.stderr)
        sys.exit(1)
    inst_token = os.environ.get("SCOPUS_INSTTOKEN")

    async with ScopusClient(api_key, inst_token=inst_token) as client:
        total = await client.count(query)
        print(f"Total results: {total}", file=sys.stderr)
        hits = await client.search(query, max_results=min(max_results, total))

    records = [_to_common(h) for h in hits]
    with open(output, "w", encoding="utf-8") as f:
        json.dump(records, f, indent=2, ensure_ascii=False)
    print(f"Retrieved {len(records)} records → {output}", file=sys.stderr)


def main() -> None:
    parser = argparse.ArgumentParser(description="Search Scopus API")
    parser.add_argument("--query", required=True, help="Scopus query string")
    parser.add_argument("--max-results", type=int, default=500)
    parser.add_argument("--output", required=True, help="Output JSON path")
    args = parser.parse_args()
    asyncio.run(_run(args.query, args.max_results, args.output))


if __name__ == "__main__":
    main()
