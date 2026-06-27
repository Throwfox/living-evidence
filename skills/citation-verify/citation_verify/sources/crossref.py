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
