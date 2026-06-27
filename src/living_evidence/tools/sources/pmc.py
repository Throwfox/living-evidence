"""PubMed Central full-text acquisition (JATS XML) via NCBI E-utilities.

Full text is fetched ONLY from PMC open-access JATS XML (elink pmid->pmcid, then
efetch from the pmc db). Paywalled PDFs are never auto-resolved — the caller
surfaces a manual-download list to the user (the /lit-extract convention). The
network fetch is injected so the module is testable offline.
"""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable

_EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
_DEFAULT_ATTEMPTS = 4


class PmcTransientError(RuntimeError):
    """A PMC fetch failed transiently (rate limit / network) after all retries.

    Distinct from 'no PMC link' (returned as None): the caller should treat this
    as 'unknown — retry', NOT as 'paywalled, request a PDF'.
    """


def _default_fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=30) as resp:  # noqa: S310
        return resp.read()


def _fetch_retry(fetch: Callable[[str], bytes], url: str, attempts: int,
                 sleep: Callable[[float], None], parse=None):
    """Fetch (and optionally parse) with exponential backoff.

    NCBI E-utilities throttles bursts in two ways: HTTP 429 (raised as OSError by
    urllib) AND, more insidiously, HTTP 200 carrying MALFORMED JSON. Both are
    transient. When `parse` is given (e.g. json.loads), a parse failure is
    retried too — otherwise a throttled malformed response would be mistaken for
    a valid 'no record' answer. Re-raise as PmcTransientError if it persists.
    """
    last: Exception | None = None
    for i in range(attempts):
        try:
            raw = fetch(url)
            return parse(raw) if parse is not None else raw
        except (OSError, ValueError) as exc:  # HTTPError/URLError (OSError) + parse (ValueError)
            last = exc
            if i < attempts - 1:
                sleep(0.34 * (2 ** i))  # 0.34, 0.68, 1.36s — stays under 3 req/s
    raise PmcTransientError(str(last))


def _elink_url(pmid: str, api_key: str | None) -> str:
    params = {"dbfrom": "pubmed", "db": "pmc", "id": pmid, "retmode": "json"}
    if api_key:
        params["api_key"] = api_key
    return f"{_EUTILS}/elink.fcgi?{urllib.parse.urlencode(params)}"


def _efetch_pmc_url(pmcid: str, api_key: str | None) -> str:
    params = {"db": "pmc", "id": pmcid, "retmode": "xml"}
    if api_key:
        params["api_key"] = api_key
    return f"{_EUTILS}/efetch.fcgi?{urllib.parse.urlencode(params)}"


def pmcid_for_pmid(pmid: str, fetch: Callable[[str], bytes] = _default_fetch,
                   api_key: str | None = None, *, attempts: int = _DEFAULT_ATTEMPTS,
                   sleep: Callable[[float], None] = time.sleep) -> str | None:
    """Return the linked PMC id (digits only, no 'PMC' prefix) or None.

    Raises PmcTransientError if the elink call keeps failing (rate limit/network)
    so the caller does not mistake a transient outage for 'no PMC link'.
    """
    # Parse inside the retry: a throttled response is malformed JSON, which must
    # be retried — NOT read as 'no PMC link'. A valid JSON with an empty linkset
    # is the genuine no-link answer and returns None below.
    data = _fetch_retry(fetch, _elink_url(pmid, api_key), attempts, sleep, parse=json.loads)
    for ls in data.get("linksets", []):
        for db in ls.get("linksetdbs", []):
            # The OA full-text link set; take the first linked id.
            for link in db.get("links", []):
                return str(link)
    return None


def _localname(tag: str) -> str:
    return tag.split("}")[-1]  # strip any XML namespace


def _norm(el) -> str:
    return " ".join("".join(el.itertext()).split())


def _render_table(tw) -> str:
    """Flatten a <table-wrap> to label + caption + pipe-delimited rows so the
    extractor sees the numbers (effect estimates / event counts live in tables)."""
    lines: list[str] = []
    label = tw.find("label")
    if label is not None and (t := _norm(label)):
        lines.append(t)
    cap = tw.find(".//caption")
    if cap is not None and (t := _norm(cap)):
        lines.append(t)
    for tr in tw.findall(".//tr"):
        cells = [_norm(c) for c in tr if _localname(c.tag) in ("td", "th")]
        if any(cells):
            lines.append(" | ".join(cells))
    return "\n".join(lines)


def _render_fig(fig) -> str:
    """A figure's image is an external file (unrecoverable from XML); keep its
    label + caption, which carry the interpretable content."""
    bits = [_norm(e) for e in (fig.find("label"), fig.find(".//caption")) if e is not None]
    return " ".join(b for b in bits if b)


def jats_to_text(xml_bytes: bytes) -> str:
    """Render PMC JATS XML to text for the extractor: article title, abstract,
    and body — INCLUDING table contents (label/caption/rows) and figure
    captions. Figures-as-images are external files and unrecoverable; their
    captions are kept. The raw XML is the lossless artifact persisted to disk;
    this rendering is what fits the prompt token budget.
    """
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return ""
    parts: list[str] = []

    title = root.find(".//article-meta//article-title")
    if title is not None and (t := _norm(title)):
        parts.append(t)
    for abs in root.findall(".//article-meta//abstract"):
        for p in abs.findall(".//p"):
            if t := _norm(p):
                parts.append(t)

    body = root.find(".//body")
    if body is not None:
        # Tables/figures can be nested INSIDE a <p> (not just siblings), so a
        # structural child-walk misses them. Two passes instead: (1) prose from
        # every p/title that is neither inside nor wrapping a float; (2) render
        # every table-wrap/fig cleanly. This keeps table numbers + captions
        # without mashing them into the surrounding paragraph text.
        float_descendants = set()
        for fl in body.iter():
            if _localname(fl.tag) in ("table-wrap", "fig"):
                float_descendants.update(id(d) for d in fl.iter())

        def _wraps_float(el) -> bool:
            return any(_localname(d.tag) in ("table-wrap", "fig")
                       for d in el.iter() if d is not el)

        for el in body.iter():
            if id(el) in float_descendants:
                continue  # belongs to a float (rendered separately)
            if _localname(el.tag) in ("title", "p") and not _wraps_float(el):
                if t := _norm(el):
                    parts.append(t)
        for fl in body.iter():
            tag = _localname(fl.tag)
            if tag == "table-wrap":
                if t := _render_table(fl):
                    parts.append(t)
            elif tag == "fig":
                if t := _render_fig(fl):
                    parts.append(t)

    out: list[str] = []
    for p in parts:  # drop consecutive duplicates
        if not out or out[-1] != p:
            out.append(p)
    return "\n\n".join(out)


def fetch_pmc_xml(pmid: str, fetch: Callable[[str], bytes] = _default_fetch,
                  api_key: str | None = None, *, attempts: int = _DEFAULT_ATTEMPTS,
                  sleep: Callable[[float], None] = time.sleep
                  ) -> tuple[bytes | None, str | None]:
    """Resolve a PMID to its raw PMC OA JATS XML (the lossless artifact).

    Returns (xml_bytes, pmcid); (None, None) when there is no PMC OA link.
    Raises PmcTransientError on a persistent throttle/network failure.
    """
    pmcid = pmcid_for_pmid(pmid, fetch=fetch, api_key=api_key, attempts=attempts, sleep=sleep)
    if pmcid is None:
        return None, None
    xml = _fetch_retry(fetch, _efetch_pmc_url(pmcid, api_key), attempts, sleep)
    return xml, pmcid


def fetch_pmc_fulltext(pmid: str, fetch: Callable[[str], bytes] = _default_fetch,
                       api_key: str | None = None, *, attempts: int = _DEFAULT_ATTEMPTS,
                       sleep: Callable[[float], None] = time.sleep
                       ) -> tuple[str | None, str | None]:
    """Resolve a PMID to PMC open-access full text.

    Returns (text, pmcid). text is None (with pmcid None) when the article has no
    PMC OA link — the caller should then request a manual PDF. Raises
    PmcTransientError on a persistent rate-limit/network failure so the caller
    can distinguish 'retry later' from 'genuinely no full text'.
    """
    pmcid = pmcid_for_pmid(pmid, fetch=fetch, api_key=api_key, attempts=attempts, sleep=sleep)
    if pmcid is None:
        return None, None
    xml = _fetch_retry(fetch, _efetch_pmc_url(pmcid, api_key), attempts, sleep)
    text = jats_to_text(xml)
    return (text or None), pmcid
