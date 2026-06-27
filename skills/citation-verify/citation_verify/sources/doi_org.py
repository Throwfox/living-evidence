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
