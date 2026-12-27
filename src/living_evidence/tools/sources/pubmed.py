"""PubMed adapter via NCBI E-utilities (esearch + efetch). Injected fetch for tests."""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path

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


def count_pubmed(query: str, *, api_key: str | None = None, fetch: Callable[[str], bytes] = None,
                 mindate: str | None = None) -> int:
    """How many records a search would return, without fetching any (free)."""
    fetch = fetch or _default_fetch
    url = _esearch_url(query, 0, api_key, mindate=mindate) + "&rettype=count"
    data = json.loads(fetch(url))
    return int(data.get("esearchresult", {}).get("count") or 0)


def _efetch_url(ids: list[str], api_key: str | None) -> str:
    params = {"db": "pubmed", "id": ",".join(ids), "retmode": "xml"}
    if api_key:
        params["api_key"] = api_key
    return f"{_EUTILS}/efetch.fcgi?{urllib.parse.urlencode(params)}"


def _text(el, path: str) -> str | None:
    found = el.find(path)
    if found is None:
        return None
    value = "".join(found.itertext()).strip()
    return value or None


def _abstract(el, path: str) -> str | None:
    value = " ".join(
        "".join(node.itertext()).strip()
        for node in el.findall(path)
    ).strip()
    return value or None


def _article_ids(el, path: str) -> dict[str, str]:
    ids: dict[str, str] = {}
    for node in el.findall(path):
        kind = node.get("IdType")
        value = (node.text or "").strip()
        if kind and value and kind not in ids:
            ids[kind] = value
    return ids


def _parse_journal_article(art) -> SourceRecord:
    title = _text(art, "./MedlineCitation/Article/ArticleTitle")
    abstract = _abstract(art, "./MedlineCitation/Article/Abstract/AbstractText")
    year_txt = _text(
        art, "./MedlineCitation/Article/Journal/JournalIssue/PubDate/Year"
    )
    year = int(year_txt) if year_txt and year_txt.isdigit() else None
    # Own PMID is the authoritative MedlineCitation/PMID; own DOI comes only
    # from the article's own ArticleIdList (not the reference list).
    pmid = _text(art, "./MedlineCitation/PMID")
    ids = _article_ids(art, "./PubmedData/ArticleIdList/ArticleId")
    pmid = pmid or ids.get("pubmed")
    doi = ids.get("doi")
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
    return SourceRecord(
        source="pubmed", venue_type=classify_venue(doi),
        pmid=pmid, doi=doi, title=title, year=year, abstract=abstract,
        raw_id=pmid, nct_refs=nct_refs, pub_types=pub_types,
    )


def _parse_book_article(art) -> SourceRecord:
    """Parse the PubmedBookArticle branch of the NLM PubMed DTD.

    Book citations place their PMID, title, abstract, publication type, and book
    publication date under BookDocument, rather than MedlineCitation/Article.
    Keep all identifier searches anchored to the citation's own BookDocument or
    PubmedBookData ArticleIdList so referenced identifiers cannot leak in.
    """
    pmid = _text(art, "./BookDocument/PMID")
    doc_ids = _article_ids(art, "./BookDocument/ArticleIdList/ArticleId")
    data_ids = _article_ids(art, "./PubmedBookData/ArticleIdList/ArticleId")
    pmid = pmid or data_ids.get("pubmed") or doc_ids.get("pubmed")
    doi = doc_ids.get("doi") or data_ids.get("doi")
    title = (_text(art, "./BookDocument/ArticleTitle")
             or _text(art, "./BookDocument/Book/BookTitle"))
    abstract = _abstract(art, "./BookDocument/Abstract/AbstractText")
    year_txt = (_text(art, "./BookDocument/Book/PubDate/Year")
                or _text(art, "./BookDocument/ContributionDate/Year")
                or _text(art, "./PubmedBookData/History/PubMedPubDate/Year"))
    year = int(year_txt) if year_txt and year_txt.isdigit() else None
    pub_types = [
        value for value in (
            "".join(node.itertext()).strip()
            for node in art.findall("./BookDocument/PublicationType")
        ) if value
    ]
    for item_list in art.findall("./BookDocument/ItemList"):
        if item_list.get("ListType") == "PublicationType":
            pub_types.extend(
                value for value in (
                    "".join(node.itertext()).strip()
                    for node in item_list.findall("./Item")
                ) if value
            )
    return SourceRecord(
        source="pubmed", venue_type=classify_venue(doi),
        pmid=pmid, doi=doi, title=title, year=year, abstract=abstract,
        raw_id=pmid, nct_refs=[], pub_types=pub_types,
    )


def _parse_articles(xml_bytes: bytes) -> list[SourceRecord]:
    root = ET.fromstring(xml_bytes)
    records: list[SourceRecord] = []
    for art in root.findall("PubmedArticle"):
        # Anchor every field to the article's OWN subtree with explicit child
        # paths. A descendant search (`.//`) would also match the cited
        # references under PubmedData/ReferenceList, whose ArticleIdList entries
        # would otherwise overwrite the article's own PMID/DOI (last-wins),
        # mis-assigning a reference's identifiers to this study.
        records.append(_parse_journal_article(art))
    for art in root.findall("PubmedBookArticle"):
        records.append(_parse_book_article(art))
    return records


def _record_types(xml_bytes: bytes) -> dict[str, str]:
    root = ET.fromstring(xml_bytes)
    result: dict[str, str] = {}
    for art in root.findall("PubmedArticle"):
        pmid = (_text(art, "./MedlineCitation/PMID")
                or _article_ids(art, "./PubmedData/ArticleIdList/ArticleId").get("pubmed"))
        if pmid:
            result[pmid] = "PubmedArticle"
    for art in root.findall("PubmedBookArticle"):
        pmid = (_text(art, "./BookDocument/PMID")
                or _article_ids(art, "./PubmedBookData/ArticleIdList/ArticleId").get("pubmed")
                or _article_ids(art, "./BookDocument/ArticleIdList/ArticleId").get("pubmed"))
        if pmid:
            result[pmid] = "PubmedBookArticle"
    return result


def _save_raw(raw_dir: str | Path | None, name: str, payload: bytes) -> None:
    if raw_dir is None:
        return
    directory = Path(raw_dir)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / name
    temporary = directory / f".{name}.tmp"
    temporary.write_bytes(payload)
    temporary.replace(target)


def _fetch_efetch(ids: list[str], fetch: Callable[[str], bytes],
                  api_key: str | None) -> tuple[bytes, bool]:
    """Fetch EFetch XML, retrying once without a rejected API key.

    NCBI returns HTTP 400/401/403 for an invalid or revoked key even when the
    PMID request itself is valid. Public EFetch remains available at the lower
    unauthenticated rate limit, so a keyless retry is safe and auditable. A bad
    PMID request still fails because the keyless request will fail as well.
    """
    try:
        return fetch(_efetch_url(ids, api_key)), False
    except urllib.error.HTTPError as exc:
        if not api_key or exc.code not in {400, 401, 403}:
            raise
    return fetch(_efetch_url(ids, None)), True


def fetch_pubmed_ids(ids: list[str],
                     fetch: Callable[[str], bytes] = _default_fetch,
                     api_key: str | None = None,
                     audit: dict | None = None,
                     raw_dir: str | Path | None = None,
                     batch_size: int = 100) -> list[SourceRecord]:
    """Fetch one frozen PMID cohort without running ESearch.

    IDs are intentionally not deduplicated here: a duplicate frozen input is a
    malformed cohort and must fail before any network call rather than silently
    changing a comparison denominator. Raw batch/retry XML can be persisted for
    a byte-stable audit trail.
    """
    normalized = [str(value).strip() for value in ids]
    if not normalized or any(not value or not value.isdigit() for value in normalized):
        raise ValueError("PMID cohort must contain one or more numeric IDs")
    if len(set(normalized)) != len(normalized):
        raise ValueError("PMID cohort contains duplicate IDs")
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1")
    if audit is not None:
        audit.update({
            "source": "pubmed", "mode": "fixed_pmids",
            "requested_ids": normalized,
            "records": {pmid: {"attempts": 0, "final_disposition": "pending"}
                        for pmid in normalized},
            "batches": [],
        })

    records: list[SourceRecord] = []
    record_types: dict[str, str] = {}
    batch_errors: list[dict] = []
    api_key_fallback_used = False
    for batch_number, start in enumerate(range(0, len(normalized), batch_size), 1):
        batch = normalized[start:start + batch_size]
        raw_name = f"efetch-batch-{batch_number:04d}.xml"
        used_key_fallback = False
        try:
            payload, used_key_fallback = _fetch_efetch(batch, fetch, api_key)
            api_key_fallback_used = api_key_fallback_used or used_key_fallback
            _save_raw(raw_dir, raw_name, payload)
            parsed = _parse_articles(payload)
            record_types.update(_record_types(payload))
        except (OSError, ValueError, ET.ParseError) as exc:
            parsed = []
            row = {"batch": batch_number, "ids": batch,
                   "type": type(exc).__name__, "message": str(exc)[:500]}
            batch_errors.append(row)
        records.extend(parsed)
        if audit is not None:
            audit["batches"].append({
                "batch": batch_number, "ids": batch, "raw_file": raw_name,
                "status": "error" if not parsed and batch_errors and
                          batch_errors[-1]["batch"] == batch_number else "fetched",
                "api_key_fallback": used_key_fallback,
            })
            for pmid in batch:
                audit["records"][pmid]["attempts"] = 1

    requested = set(normalized)
    unexpected = [r for r in records if not r.pmid or r.pmid not in requested]
    if unexpected and audit is not None:
        audit["unexpected_records"] = [{
            "pmid": r.pmid, "doi": r.doi, "title": r.title,
            "final_disposition": "excluded_unrequested",
        } for r in unexpected]
    records = [r for r in records if r.pmid in requested]
    found = {r.pmid for r in records if r.pmid}

    for pmid in normalized:
        if pmid in found:
            continue
        used_key_fallback = False
        try:
            payload, used_key_fallback = _fetch_efetch([pmid], fetch, api_key)
            api_key_fallback_used = api_key_fallback_used or used_key_fallback
            _save_raw(raw_dir, f"efetch-retry-{pmid}.xml", payload)
            retried = _parse_articles(payload)
            record_types.update(_record_types(payload))
        except (OSError, ValueError, ET.ParseError) as exc:
            retried = []
            if audit is not None:
                audit["records"][pmid]["error"] = type(exc).__name__
        if audit is not None:
            audit["records"][pmid]["attempts"] = 2
            if used_key_fallback:
                audit["records"][pmid]["api_key_fallback"] = True
        exact = [r for r in retried if r.pmid == pmid]
        if exact:
            records.extend(exact)
            found.add(pmid)

    if audit is not None:
        if batch_errors:
            audit["batch_errors"] = batch_errors
            # Keep the original single-error key for compatibility with existing
            # callers/tests while supporting multiple bounded batches.
            if len(batch_errors) == 1:
                audit["batch_error"] = {
                    "type": batch_errors[0]["type"],
                    "message": batch_errors[0]["message"],
                }
        for pmid in normalized:
            row = audit["records"][pmid]
            row["final_disposition"] = (
                "retrieved" if pmid in found else "unresolved_after_retry"
            )
            if pmid in record_types:
                row["record_type"] = record_types[pmid]
        audit["retrieved_ids"] = sorted(found)
        audit["missing_ids"] = [pmid for pmid in normalized if pmid not in found]
        audit["api_key_fallback_used"] = api_key_fallback_used
    return records


def search_pubmed(query: str, retmax: int = 50,
                  fetch: Callable[[str], bytes] = _default_fetch,
                  api_key: str | None = None,
                  mindate: str | None = None,
                  audit: dict | None = None) -> list[SourceRecord]:
    """Search PubMed and return normalized SourceRecords (esearch then efetch).
    `mindate` (YYYY-MM-DD) restricts to records with Entrez date >= mindate
    (incremental pulls, P5)."""
    es = json.loads(fetch(_esearch_url(query, retmax, api_key, mindate=mindate)))
    idlist = [str(x) for x in es.get("esearchresult", {}).get("idlist", [])]
    if audit is not None:
        audit.update({
            "source": "pubmed", "query": query, "requested_ids": idlist,
            "records": {pmid: {"attempts": 0, "final_disposition": "pending"}
                        for pmid in idlist},
        })
        count = es.get("esearchresult", {}).get("count")
        if count is not None:            # every record the search has, not only those asked for
            audit["records_found"] = int(count)
    if not idlist:
        if audit is not None:
            audit["retrieved_ids"] = []
            audit["missing_ids"] = []
        return []
    fixed_audit: dict | None = {} if audit is not None else None
    records = fetch_pubmed_ids(
        idlist, fetch=fetch, api_key=api_key, audit=fixed_audit,
    )
    if audit is not None and fixed_audit is not None:
        # Preserve the ESearch query/mode while reusing the fixed-ID fetcher's
        # complete per-ID ledger and bounded batching behavior.
        fixed_audit.pop("source", None)
        fixed_audit.pop("mode", None)
        fixed_audit.pop("requested_ids", None)
        audit.update(fixed_audit)
    return records
