"""PubMed E-utilities source adapter (also used by sources.medline/web).

HTTP is injected (`get`/`get_text`) so tests never touch the network - see
CLAUDE.md's "Testing conventions" for this repo's own injected-fetcher rule.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET

ESEARCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
EFETCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"


def search(query: str, get, *, api_key: str | None = None, retmax: int = 500) -> list[str]:
    """Return PMIDs for a query. `get(url, params) -> dict` (parsed JSON) is injected."""
    params = {"db": "pubmed", "term": query, "retmax": retmax, "retmode": "json"}
    if api_key:
        params["api_key"] = api_key
    data = get(ESEARCH_URL, params)
    return data["esearchresult"]["idlist"]


def fetch(
    pmids: list[str],
    get_text,
    *,
    api_key: str | None = None,
    batch_size: int = 200,
    source: str = "pubmed",
    round_: int = 1,
) -> list[dict]:
    """Fetch title/abstract/metadata for PMIDs. `get_text(url, params) -> str` (raw XML) is injected."""
    records: list[dict] = []
    for i in range(0, len(pmids), batch_size):
        batch = pmids[i:i + batch_size]
        params = {"db": "pubmed", "id": ",".join(batch), "rettype": "abstract", "retmode": "xml"}
        if api_key:
            params["api_key"] = api_key
        xml_text = get_text(EFETCH_URL, params)
        records.extend(_parse_efetch_xml(xml_text, source=source, round_=round_))
    return records


def _parse_efetch_xml(xml_text: str, *, source: str, round_: int) -> list[dict]:
    root = ET.fromstring(xml_text)
    records = []
    for article in root.findall(".//PubmedArticle"):
        pmid = article.findtext(".//PMID") or ""
        title = article.findtext(".//ArticleTitle") or ""
        abstract_parts = article.findall(".//AbstractText")
        abstract = " ".join(p.text or "" for p in abstract_parts if p.text) or None
        journal = article.findtext(".//Journal/Title") or ""
        year = article.findtext(".//PubDate/Year") or ""
        doi = None
        for aid in article.findall(".//ArticleId"):
            if aid.get("IdType") == "doi":
                doi = aid.text
        records.append({
            "paper_id": f"PMID:{pmid}",
            "title": title,
            "abstract": abstract,
            "journal": journal,
            "year": year,
            "doi": doi,
            "source": source,
            "round": round_,
        })
    return records
