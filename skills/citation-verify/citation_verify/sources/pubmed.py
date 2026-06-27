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
