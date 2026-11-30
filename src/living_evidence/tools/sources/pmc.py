"""PubMed Central full-text acquisition (JATS XML) via NCBI E-utilities.

This module handles the PMC JATS route (elink pmid->pmcid, then efetch from the
pmc db). The extraction pipeline may subsequently try a separately licensed DOI
open-access route. The network fetch is injected so this module is testable
offline.
"""
from __future__ import annotations

import json
import time
import urllib.error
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


def _without_api_key(url: str) -> str:
    """Return an E-utilities URL with only the ``api_key`` parameter removed."""
    parsed = urllib.parse.urlsplit(url)
    query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    query = [(key, value) for key, value in query if key != "api_key"]
    return urllib.parse.urlunsplit((
        parsed.scheme, parsed.netloc, parsed.path,
        urllib.parse.urlencode(query), parsed.fragment,
    ))


def _with_api_key_fallback(fetch: Callable[[str], bytes], api_key: str | None,
                           audit: dict | None = None) -> Callable[[str], bytes]:
    """Retry a rejected authenticated NCBI request once without the key.

    An invalid or revoked key must not make a public PMC record look
    unavailable.  The public request remains subject to the normal bounded
    retry policy, and the fallback is retained in the caller's audit record.
    """
    def wrapped(url: str) -> bytes:
        try:
            return fetch(url)
        except urllib.error.HTTPError as exc:
            if not api_key or "api_key=" not in url or exc.code not in {400, 401, 403}:
                raise
            if audit is not None:
                audit["api_key_fallback_used"] = True
                audit.setdefault("api_key_fallback_statuses", []).append(exc.code)
            return fetch(_without_api_key(url))

    return wrapped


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


def _parse_elink(raw: bytes) -> dict:
    """Parse enough of an ELink response to distinguish empty from broken."""
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("NCBI ELink response must be a JSON object")
    if data.get("error"):
        raise ValueError(f"NCBI ELink error: {data['error']}")
    if "linksets" not in data:
        raise ValueError("NCBI ELink response is missing linksets")
    linksets = data["linksets"]
    if not isinstance(linksets, list):
        raise ValueError("NCBI ELink linksets must be a list")
    for linkset in linksets:
        if not isinstance(linkset, dict):
            raise ValueError("NCBI ELink linkset must be an object")
        databases = linkset.get("linksetdbs", [])
        if not isinstance(databases, list):
            raise ValueError("NCBI ELink linksetdbs must be a list")
        for database in databases:
            if not isinstance(database, dict):
                raise ValueError("NCBI ELink database link must be an object")
            if not isinstance(database.get("links", []), list):
                raise ValueError("NCBI ELink links must be a list")
    return data


def _parse_pmc_document(raw: bytes) -> bytes:
    """Reject throttling/error pages before they can look like missing text."""
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError(f"invalid PMC XML: {exc}") from exc
    if not any(_localname(element.tag) == "article" for element in root.iter()):
        raise ValueError("PMC response contains no article")
    return raw


def _elink_url(pmid: str, api_key: str | None) -> str:
    # An unrestricted db=pmc request also returns ``pubmed_pmc_refs``
    # (articles merely cited by the PubMed record).  Only the article's own
    # PubMed -> PMC mapping is eligible for automatic full-text acquisition.
    params = {"dbfrom": "pubmed", "db": "pmc", "id": pmid,
              "linkname": "pubmed_pmc", "retmode": "json"}
    if api_key:
        params["api_key"] = api_key
    return f"{_EUTILS}/elink.fcgi?{urllib.parse.urlencode(params)}"


def _efetch_pmc_url(pmcid: str, api_key: str | None) -> str:
    params = {"db": "pmc", "id": pmcid, "retmode": "xml"}
    if api_key:
        params["api_key"] = api_key
    return f"{_EUTILS}/efetch.fcgi?{urllib.parse.urlencode(params)}"


def pmcids_for_pmid(pmid: str, fetch: Callable[[str], bytes] = _default_fetch,
                    api_key: str | None = None, *, attempts: int = _DEFAULT_ATTEMPTS,
                    sleep: Callable[[float], None] = time.sleep,
                    audit: dict | None = None) -> list[str]:
    """Return every linked PMC id (digits only), retaining response order.

    Raises PmcTransientError if the elink call keeps failing (rate limit/network)
    so the caller does not mistake a transient outage for 'no PMC link'.
    """
    # Parse inside the retry: a throttled response is malformed JSON, which must
    # be retried — NOT read as 'no PMC link'. A valid JSON with an empty linkset
    # is the genuine no-link answer and returns None below.
    guarded_fetch = _with_api_key_fallback(fetch, api_key, audit)
    data = _fetch_retry(guarded_fetch, _elink_url(pmid, api_key), attempts, sleep,
                        parse=_parse_elink)
    result: list[str] = []
    for ls in data.get("linksets", []):
        for db in ls.get("linksetdbs", []):
            # Defense in depth in case an upstream cache or test double ignores
            # the requested linkname.  Reference/citation links are never exact
            # article mappings.
            if db.get("dbto") != "pmc" or db.get("linkname") != "pubmed_pmc":
                continue
            for link in db.get("links", []):
                value = str(link)
                if value not in result:
                    result.append(value)
    return result


def pmcid_for_pmid(pmid: str, fetch: Callable[[str], bytes] = _default_fetch,
                   api_key: str | None = None, *, attempts: int = _DEFAULT_ATTEMPTS,
                   sleep: Callable[[float], None] = time.sleep) -> str | None:
    """Backward-compatible first linked PMC id, or None."""
    values = pmcids_for_pmid(
        pmid, fetch=fetch, api_key=api_key, attempts=attempts, sleep=sleep)
    return values[0] if values else None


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
    and body — INCLUDING table contents (label/caption/rows), figure
    captions, and floats stored outside the body. Figures-as-images are external
    files and unrecoverable; their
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
        parts.append(f"# {t}")
    abstract_added = False
    for abs in root.findall(".//article-meta//abstract"):
        for p in abs.findall(".//p"):
            if t := _norm(p):
                if not abstract_added:
                    parts.append("## Abstract")
                    abstract_added = True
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
                    parts.append(f"## {t}" if _localname(el.tag) == "title" else t)
        for fl in body.iter():
            tag = _localname(fl.tag)
            if tag == "table-wrap":
                if t := _render_table(fl):
                    parts.append(t)
            elif tag == "fig":
                if t := _render_fig(fl):
                    parts.append(t)

    # JATS commonly stores floats after <body>. They are part of the source,
    # even though the body walk above cannot reach them.
    body_ids = {id(el) for el in body.iter()} if body is not None else set()
    for fl in root.iter():
        if id(fl) in body_ids:
            continue
        tag = _localname(fl.tag)
        if tag == "table-wrap":
            if (t := _render_table(fl)) and t not in parts:
                parts.append(t)
        elif tag == "fig":
            if (t := _render_fig(fl)) and t not in parts:
                parts.append(t)

    out: list[str] = []
    for p in parts:  # drop consecutive duplicates
        if not out or out[-1] != p:
            out.append(p)
    return "\n\n".join(out)


def fetch_pmc_xml(pmid: str, fetch: Callable[[str], bytes] = _default_fetch,
                  api_key: str | None = None, *, attempts: int = _DEFAULT_ATTEMPTS,
                  sleep: Callable[[float], None] = time.sleep,
                  audit: dict | None = None,
                  ) -> tuple[bytes | None, str | None]:
    """Resolve a PMID to its raw PMC OA JATS XML (the lossless artifact).

    Returns (xml_bytes, pmcid); (None, None) when there is no PMC OA link.
    Raises PmcTransientError on a persistent throttle/network failure.
    """
    pmcids = pmcids_for_pmid(
        pmid, fetch=fetch, api_key=api_key, attempts=attempts, sleep=sleep,
        audit=audit)
    if not pmcids:
        return None, None
    requested = "".join(character for character in str(pmid) if character.isdigit())
    fallback: tuple[bytes, str] | None = None
    transient: PmcTransientError | None = None
    guarded_fetch = _with_api_key_fallback(fetch, api_key, audit)
    for pmcid in pmcids:
        try:
            xml = _fetch_retry(
                guarded_fetch, _efetch_pmc_url(pmcid, api_key), attempts, sleep,
                parse=_parse_pmc_document)
        except PmcTransientError as exc:
            transient = exc
            continue
        if fallback is None:
            fallback = (xml, pmcid)
        root = ET.fromstring(xml)
        embedded = {
            "".join(character for character in "".join(element.itertext())
                    if character.isdigit())
            for element in root.iter()
            if (_localname(element.tag) == "article-id" and
                (element.attrib.get("pub-id-type") or "").lower() == "pmid")
        }
        if requested and requested in embedded:
            return xml, pmcid
    if transient is not None:
        raise transient
    # Preserve the first valid document for the pipeline's stricter PMID/DOI/
    # title gate, which may still establish identity when JATS omits a PMID.
    return fallback if fallback is not None else (None, None)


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
    xml, pmcid = fetch_pmc_xml(
        pmid, fetch=fetch, api_key=api_key, attempts=attempts, sleep=sleep)
    if xml is None:
        return None, None
    text = jats_to_text(xml)
    return (text or None), pmcid
