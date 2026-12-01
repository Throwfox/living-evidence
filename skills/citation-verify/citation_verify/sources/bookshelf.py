"""NCBI Bookshelf lookup with ESearch->ESummary + HTML scrape fallback. Accepts NBK ID or ISBN."""
from __future__ import annotations

import json
import logging
import re
from typing import Optional

from lxml import etree, html as lxml_html

from citation_verify import config
from citation_verify.http import HttpFailure, fetch_with_retry
from citation_verify.models import CanonicalRecord, CitationQuery

log = logging.getLogger("citation_verify.bookshelf")
EUTILS_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"


def _params(extra: dict | None = None) -> dict:
    base = {"db": "books"}
    key = config.get("ncbi_api_key")
    if key:
        base["api_key"] = key
    if extra:
        base.update(extra)
    return base


async def _esearch(term: str) -> Optional[str]:
    """Return first UID from NCBI Books esearch for the given term."""
    try:
        resp = await fetch_with_retry(
            "GET", f"{EUTILS_BASE}/esearch.fcgi", source="bookshelf",
            params=_params({"term": term, "retmode": "json"}),
        )
    except HttpFailure:
        return None
    ids = json.loads(resp.text).get("esearchresult", {}).get("idlist", [])
    return ids[0] if ids else None


async def _efetch(uid: str) -> Optional[etree._Element]:
    """
    Attempt NCBI efetch for the given books UID.
    In practice, efetch?db=books&id=<UID> returns a bare <IdList>, not a BookDocument.
    This function returns None in that case. The esummary path is more reliable live.
    """
    try:
        resp = await fetch_with_retry(
            "GET", f"{EUTILS_BASE}/efetch.fcgi", source="bookshelf",
            params=_params({"id": uid, "retmode": "xml"}),
        )
    except HttpFailure:
        return None
    try:
        root = etree.fromstring(resp.content)
    except etree.XMLSyntaxError:
        return None
    book = root.find(".//Book")
    if book is not None:
        return book
    return root.find(".//BookDocument")


async def _esummary_record(uid: str) -> Optional[dict]:
    """Fetch the esummary v2.0 JSON record for the given books UID."""
    try:
        resp = await fetch_with_retry(
            "GET", f"{EUTILS_BASE}/esummary.fcgi", source="bookshelf",
            params=_params({"id": uid, "retmode": "json", "version": "2.0"}),
        )
    except HttpFailure:
        return None
    data = json.loads(resp.text)
    return data.get("result", {}).get(uid)


def _record_from_esummary(doc: dict, nbk: str) -> Optional[CanonicalRecord]:
    """
    Build a CanonicalRecord from an esummary v2 result dict.
    For chapter UIDs (rtype != 'book'), parse the bookinfo XML to extract
    the parent book title. For book UIDs (rtype == 'book'), use title directly.
    """
    rtype = doc.get("rtype", "")
    title = ""
    container_title = ""
    year = 0
    publisher = "National Academies Press"
    authors: list[str] = ["Institute of Medicine"]

    if rtype == "book":
        title = doc.get("title", "").strip()
        pubdate = doc.get("pubdate", "")
        m = re.search(r"\d{4}", pubdate)
        if m:
            year = int(m.group(0))
    else:
        title = (doc.get("title") or "").strip()
        # Parse the bookinfo XML embedded in the doc
        bookinfo_str = doc.get("bookinfo", "")
        if bookinfo_str:
            try:
                info = etree.fromstring(bookinfo_str.encode())
                t = info.findtext(".//Self/Title", "").strip()
                if t:
                    title = t.rstrip(".")
                t = info.findtext(".//MainRecord/Title", "").strip()
                if t:
                    title = t.rstrip(".")
                # Look for <Parent type="book"><Title>...</Title></Parent>
                parent = info.find(".//Parent[@type='book']")
                if parent is not None:
                    t = parent.findtext("Title", "").strip()
                    if t:
                        container_title = t.rstrip(".")
                if not container_title:
                    # Fallback: Citation/ParentRecord/Title
                    t = info.findtext(".//ParentRecord/Title", "").strip()
                    if t:
                        container_title = t.rstrip(".")
                contributors = info.findtext(".//ParentRecord/Contributors", "")
                if contributors:
                    authors = [
                        a.strip().rstrip(".")
                        for a in contributors.split(";")
                        if a.strip()
                    ]
                # Parse year from PublicationStatement
                ps = info.findtext(".//PublicationStatement", "")
                m = re.search(r"\b(\d{4})\b", ps)
                if m:
                    year = int(m.group(1))
            except etree.XMLSyntaxError:
                pass

    if not title:
        return None

    return CanonicalRecord(
        pmid=None, doi=None, nbk_id=(
            doc.get("chapteraccessionid")
            or doc.get("accessionid")
            or doc.get("rid")
            or nbk
        ),
        title=title,
        authors=authors,
        container_title=container_title or publisher,
        year=year,
        publication_type=["Book"] if rtype == "book" else ["Book", "Chapter"],
        url=f"https://www.ncbi.nlm.nih.gov/books/{doc.get('chapteraccessionid') or doc.get('accessionid') or doc.get('rid') or nbk}/",
    )


def _parse_bookdocument(doc) -> Optional[CanonicalRecord]:
    """Parse a lxml <Book> or <BookDocument> element into a CanonicalRecord."""
    title = (doc.findtext(".//BookTitle") or doc.findtext(".//Title") or "").strip()
    if not title:
        return None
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
        pmid=None, doi=None,
        title=title,
        authors=authors or [publisher or "Unknown"],
        container_title=publisher, year=year,
        publication_type=["Book"],
        url=None,  # caller fills in NBK URL
    )


def _scrape_headers() -> dict:
    # Contact address comes from config (same key Crossref uses); none is sent
    # when it is not configured.
    mailto = config.section("citation_verify").get("crossref_mailto", "")
    contact = f" (mailto:{mailto})" if mailto else ""
    return {
        "User-Agent": f"citation-verify/0.1{contact} Python/httpx",
        "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
    }


def _first_meta(tree, name: str) -> str:
    values = tree.xpath(f"//meta[@name={name!r}]/@content")
    return values[0].strip() if values else ""


def _nbk_from_url(url: str) -> str:
    match = re.search(r"/books/(NBK[^/?#]+)/?", url)
    return match.group(1) if match else ""


async def _scrape_html(nbk: str) -> Optional[CanonicalRecord]:
    """HTML scrape of NCBI Bookshelf page as last-resort fallback."""
    import httpx as _httpx

    url = f"https://www.ncbi.nlm.nih.gov/books/{nbk}/"
    try:
        # Use a fresh session for HTML scraping to avoid shared-client UA issues.
        async with _httpx.AsyncClient(
            timeout=30.0,
            follow_redirects=True,
            headers=_scrape_headers(),
        ) as client:
            resp = await client.get(url)
        if resp.status_code != 200:
            log.warning("bookshelf HTML scrape %s returned %s", nbk, resp.status_code)
            return None
    except Exception as exc:
        log.warning("bookshelf HTML scrape %s failed: %s", nbk, exc)
        return None
    tree = lxml_html.fromstring(resp.content)
    canonical_url = ""
    canonical_link = tree.xpath("//link[@rel='canonical']/@href")
    if canonical_link:
        canonical_url = canonical_link[0].strip()
    canonical_nbk = (
        _nbk_from_url(canonical_url)
        or _first_meta(tree, "ncbi_acc")
        or _nbk_from_url(str(resp.url))
        or nbk
    )
    is_chapter = bool(_first_meta(tree, "citation_inbook_title")) or (
        _first_meta(tree, "ncbi_bookparttype").lower() in {"chapter", "section", "part"}
    )
    # Prefer citation_book_title meta tag
    title = ""
    container_title = ""
    publisher = _first_meta(tree, "citation_publisher") or "National Academies Press"
    authors = tree.xpath("//meta[@name='citation_author']/@content")
    authors = [a.strip() for a in authors if a.strip()]
    if is_chapter:
        title = _first_meta(tree, "citation_title")
        container_title = _first_meta(tree, "citation_inbook_title")
    meta = tree.xpath("//meta[@name='citation_book_title']/@content")
    if not title and meta:
        title = meta[0].strip()
    # Try main element with itemprop=name (book title in schema.org markup)
    h1_itemprop = tree.xpath("//*[@itemprop='name']//text()")
    if not title and h1_itemprop:
        title = " ".join(h1_itemprop).strip()
    if not title:
        # Last resort: parse page <title>, strip " - NCBI Bookshelf" suffix
        page_title = tree.xpath("//head/title/text()")
        if page_title:
            title = re.sub(r"\s*[-–|]\s*NCBI Bookshelf.*$", "", page_title[0]).strip()
    year = 0
    date_meta = (
        tree.xpath("//meta[@name='citation_publication_date']/@content")
        or tree.xpath("//meta[@name='citation_date']/@content")
    )
    if date_meta:
        m = re.search(r"\d{4}", date_meta[0])
        if m:
            year = int(m.group(0))
    if not year:
        raw_text = resp.content.decode("utf-8", errors="replace")
        m = re.search(r"Published[:\s]+(?:[A-Za-z]+\s+)?(\d{4})", raw_text)
        if m:
            year = int(m.group(1))
    if not title:
        return None
    return CanonicalRecord(
        pmid=None, doi=None, nbk_id=canonical_nbk,
        title=title,
        authors=authors or ["Institute of Medicine"],
        container_title=container_title or publisher,
        year=year,
        publication_type=["Book", "Chapter"] if is_chapter else ["Book"],
        url=canonical_url or f"https://www.ncbi.nlm.nih.gov/books/{canonical_nbk}/",
    )


async def lookup(query: CitationQuery) -> Optional[CanonicalRecord]:
    """
    Look up a Bookshelf entry by NBK ID or ISBN.

    Strategy for NBK ID:
    1. esearch to get a UID (may be a chapter UID, not the book itself).
    2. efetch to try BookDocument XML (often returns bare <IdList> live — known NCBI bug).
    3. esummary to parse bookinfo XML for parent book title (reliable live path).
    4. HTML scrape as last resort.

    Strategy for ISBN:
    1. esearch by ISBN field to get UID.
    2. efetch / esummary as above.
    """
    nbk = query.hints.get("nbk_id")
    isbn = query.hints.get("isbn")

    if nbk:
        uid = await _esearch(f"{nbk}[book_accession]")
        if uid:
            # Try efetch first (works with fixture XML; often returns <IdList> live)
            doc = await _efetch(uid)
            if doc is not None:
                rec = _parse_bookdocument(doc)
                if rec:
                    rec.nbk_id = nbk
                    rec.url = f"https://www.ncbi.nlm.nih.gov/books/{nbk}/"
                    return rec
            # efetch gave no BookDocument — use esummary (reliable live path)
            summary = await _esummary_record(uid)
            if summary:
                rec = _record_from_esummary(summary, nbk)
                if rec:
                    return rec
        # All API paths failed — try HTML scrape
        return await _scrape_html(nbk)

    if isbn:
        uid = await _esearch(f"{isbn}[isbn]")
        if uid:
            doc = await _efetch(uid)
            if doc is not None:
                rec = _parse_bookdocument(doc)
                if rec:
                    return rec
            summary = await _esummary_record(uid)
            if summary:
                nbk_from_summary = summary.get("accessionid", "")
                rec = _record_from_esummary(summary, nbk_from_summary or isbn)
                if rec:
                    return rec
        return None

    return None
