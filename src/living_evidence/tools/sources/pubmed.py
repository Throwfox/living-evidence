"""PubMed adapter via NCBI E-utilities (esearch + efetch). Injected fetch for tests."""
from __future__ import annotations

import json
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable

from living_evidence.tools.sources.records import SourceRecord
from living_evidence.tools.sources.venue import classify_venue

_EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"


def _default_fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=30) as resp:  # noqa: S310
        return resp.read()


def _esearch_url(query: str, retmax: int, api_key: str | None,
                 mindate: str | None = None) -> str:
    params = {"db": "pubmed", "term": query, "retmax": str(retmax), "retmode": "json"}
    if mindate:
        # Incremental pull (P5): Entrez date >= mindate. eutils wants YYYY/MM/DD,
        # and IGNORES mindate unless maxdate is also present — so pair it with an
        # open far-future upper bound.
        params["mindate"] = mindate.replace("-", "/")
        params["maxdate"] = "3000"
        params["datetype"] = "edat"
    if api_key:
        params["api_key"] = api_key
    return f"{_EUTILS}/esearch.fcgi?{urllib.parse.urlencode(params)}"


def _efetch_url(ids: list[str], api_key: str | None) -> str:
    params = {"db": "pubmed", "id": ",".join(ids), "retmode": "xml"}
    if api_key:
        params["api_key"] = api_key
    return f"{_EUTILS}/efetch.fcgi?{urllib.parse.urlencode(params)}"


def _text(el, path: str) -> str | None:
    found = el.find(path)
    return found.text if found is not None and found.text else None


def _parse_articles(xml_bytes: bytes) -> list[SourceRecord]:
    root = ET.fromstring(xml_bytes)
    records: list[SourceRecord] = []
    for art in root.findall("PubmedArticle"):
        # Anchor every field to the article's OWN subtree with explicit child
        # paths. A descendant search (`.//`) would also match the cited
        # references under PubmedData/ReferenceList, whose ArticleIdList entries
        # would otherwise overwrite the article's own PMID/DOI (last-wins),
        # mis-assigning a reference's identifiers to this study.
        title = _text(art, "./MedlineCitation/Article/ArticleTitle")
        abstract = " ".join(
            (n.text or "")
            for n in art.findall("./MedlineCitation/Article/Abstract/AbstractText")
        ).strip() or None
        year_txt = _text(
            art, "./MedlineCitation/Article/Journal/JournalIssue/PubDate/Year"
        )
        year = int(year_txt) if year_txt and year_txt.isdigit() else None
        # Own PMID is the authoritative MedlineCitation/PMID; own DOI comes only
        # from the article's own ArticleIdList (not the reference list).
        pmid = _text(art, "./MedlineCitation/PMID")
        doi = None
        for aid in art.findall("./PubmedData/ArticleIdList/ArticleId"):
            kind = aid.get("IdType")
            if kind == "pubmed" and pmid is None:
                pmid = aid.text
            elif kind == "doi" and doi is None:
                doi = aid.text
        nct_refs: list[str] = []
        for db in art.findall("./MedlineCitation/Article/DataBankList/DataBank"):
            name = db.findtext("DataBankName")
            if name == "ClinicalTrials.gov":
                for acc in db.findall(".//AccessionNumberList/AccessionNumber"):
                    if acc.text and acc.text.strip().startswith("NCT"):
                        nct_refs.append(acc.text.strip())
        pub_types = [
            pt.text for pt in art.findall(
                "./MedlineCitation/Article/PublicationTypeList/PublicationType"
            ) if pt.text
        ]
        records.append(SourceRecord(
            source="pubmed", venue_type=classify_venue(doi),
            pmid=pmid, doi=doi, title=title, year=year, abstract=abstract,
            raw_id=pmid, nct_refs=nct_refs, pub_types=pub_types,
        ))
    return records


def search_pubmed(query: str, retmax: int = 50,
                  fetch: Callable[[str], bytes] = _default_fetch,
                  api_key: str | None = None,
                  mindate: str | None = None) -> list[SourceRecord]:
    """Search PubMed and return normalized SourceRecords (esearch then efetch).
    `mindate` (YYYY-MM-DD) restricts to records with Entrez date >= mindate
    (incremental pulls, P5)."""
    es = json.loads(fetch(_esearch_url(query, retmax, api_key, mindate=mindate)))
    idlist = es.get("esearchresult", {}).get("idlist", [])
    if not idlist:
        return []
    return _parse_articles(fetch(_efetch_url(idlist, api_key)))
