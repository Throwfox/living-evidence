"""National Academies Press DOI resolver. Used for 10.17226/* prefix only.

NAP no longer includes citation_* / DC.* meta tags (as of 2025-2026 redesign).
Parser falls back to:
  1. og:title — carries the book title (sometimes with year appended).
  2. Canonical citation <p> in the page body — reliable "Author.  YYYY. Title." format.
  3. <title> tag, stripped of site suffix.
"""
from __future__ import annotations

import logging
import re
from typing import Optional

from lxml import html as lxml_html

from citation_verify.http import HttpFailure, fetch_with_retry
from citation_verify.models import CanonicalRecord, CitationQuery

log = logging.getLogger("citation_verify.nap")

# Matches the recommended-citation paragraph: "Author.  YYYY. Title. Publisher."
_CITE_YEAR_RE = re.compile(r"\.\s{1,3}(\d{4})\.")


def _meta_name(tree, name: str) -> Optional[str]:
    el = tree.xpath(f"//meta[@name='{name}']/@content")
    return el[0].strip() if el else None


def _meta_prop(tree, prop: str) -> Optional[str]:
    el = tree.xpath(f"//meta[@property='{prop}']/@content")
    return el[0].strip() if el else None


def _extract_title(tree) -> str:
    """Return best-effort title from og:title, twitter:title, or <title>."""
    for source in (
        _meta_prop(tree, "og:title"),
        _meta_name(tree, "twitter:title"),
    ):
        if source:
            # Strip trailing 4-digit year that NAP sometimes appends (e.g., "Title 2010")
            return re.sub(r"\s+\d{4}\s*$", "", source).strip()

    page_title = (tree.xpath("//title/text()") or [""])[0].strip()
    # Strip " | The National Academies Press" suffix
    return re.sub(r"\s*\|\s*.*$", "", page_title).strip()


def _extract_year(tree) -> int:
    """Return publication year from the recommended-citation paragraph or og:title."""
    # 1. Look for a <p> element that contains the canonical "Author.  YYYY. Title." citation.
    #    NAP renders this in a visible citation block on every book page.
    for p in tree.xpath("//p"):
        text = p.text_content()
        m = _CITE_YEAR_RE.search(text)
        if m:
            year_candidate = int(m.group(1))
            # Sanity: plausible publication year (1863-2099)
            if 1863 <= year_candidate <= 2099:
                return year_candidate

    # 2. Fallback: trailing year at end of og:title or twitter:title.
    for source in (
        _meta_prop(tree, "og:title"),
        _meta_name(tree, "twitter:title"),
    ):
        if source:
            m = re.search(r"\b(\d{4})\s*$", source)
            if m:
                y = int(m.group(1))
                if 1863 <= y <= 2099:
                    return y

    return 0


def _extract_authors(tree) -> list[str]:
    """Extract author list from the citation paragraph, else return org fallback."""
    for p in tree.xpath("//p"):
        text = p.text_content().strip()
        # Pattern: "Author Name(s).  YYYY."  — author is everything before the first ".  YYYY."
        m = re.match(r"^(.+?)\.\s{1,3}\d{4}\.", text)
        if m:
            author_chunk = m.group(1).strip()
            # Split on "; " or ", and " separators if multiple authors present
            if "; " in author_chunk:
                return [a.strip() for a in author_chunk.split(";") if a.strip()]
            return [author_chunk]

    # Fallback: institutional author
    return ["National Academies Press"]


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

    title = _extract_title(tree)
    year = _extract_year(tree)
    authors = _extract_authors(tree)

    return CanonicalRecord(
        pmid=None,
        doi=doi,
        title=title,
        authors=authors,
        container_title="National Academies Press",
        year=year,
        publication_type=["Book", "Policy Document"],
        url=str(resp.url),
    )
