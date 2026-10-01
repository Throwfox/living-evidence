"""Embase source adapter - Elsevier Embase Search API (daas-xml) + RIS fallback.

HTTP is injected (`get_text(url, params, headers) -> str`) so tests never
touch the network. Element names follow Elsevier's "EMBASE API Getting
Started Guide" v3 (June 2024) sec. 4; matching is by XML local name so a
namespace-URI change in live responses can't break parsing.
"""
from __future__ import annotations

import time
import xml.etree.ElementTree as ET
from pathlib import Path

from lit_search.http import AuthError, get_with_retry
from lit_search.sources.ris import first, parse_ris_text

SEARCH_URL = "https://api.elsevier.com/content/embase/article"
PAGE_SIZE = 200          # API maximum per page
MIN_INTERVAL = 0.2       # API allows 6 req/s per key


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(el, name):
    if el is None:
        return None
    return next((c for c in el if _local(c.tag) == name), None)


def _children(el, name):
    return [] if el is None else [c for c in el if _local(c.tag) == name]


def _path(el, *names):
    for name in names:
        el = _child(el, name)
    return el


def _text(el) -> str:
    return "".join(el.itertext()).strip() if el is not None else ""


def _prefer_original(els):
    return next((e for e in els if e.get("original") == "y"), els[0] if els else None)


def _parse_bibrecord(rec, round_: int) -> dict:
    idlist = _path(rec, "item-info", "itemidlist")
    ids = {e.get("idtype"): _text(e) for e in _children(idlist, "itemid")}
    doi = _text(_child(idlist, "doi")) or None
    head = _child(rec, "head")

    title_el = _prefer_original(_children(_child(head, "citation-title"), "titletext"))
    abstract_el = _prefer_original(_children(_child(head, "abstracts"), "abstract"))
    paras = [] if abstract_el is None else [_text(p) for p in abstract_el.iter() if _local(p.tag) == "para"]

    authors = []
    for group in _children(head, "author-group"):
        for a in _children(group, "author"):
            name = _text(_child(a, "indexed-name"))
            if not name:
                name = f"{_text(_child(a, 'surname'))} {_text(_child(a, 'initials'))}".strip()
            if name:
                authors.append(name)

    source = _child(head, "source")
    pubyear = _child(source, "publicationyear")
    year_raw = pubyear.get("first", "") if pubyear is not None else _text(_path(source, "publicationdate", "year"))
    year = int(year_raw[:4]) if year_raw[:4].isdigit() else None
    ctype = _path(head, "citation-info", "citation-type")
    pui = ids.get("PUI")

    return {
        "paper_id": f"EMBASE:{pui}" if pui else (f"DOI:{doi}" if doi else ""),
        "title": _text(title_el),
        "abstract": " ".join(p for p in paras if p) or None,
        "authors": authors,
        "year": year,
        "journal": _text(_child(source, "sourcetitle")),
        "doi": doi,
        "pmid": ids.get("MEDL") or None,
        "pub_type": ctype.get("code") if ctype is not None else None,
        "source": "embase",
        "round": round_,
    }


def parse_search_xml(xml_text: str, *, round_: int = 1) -> list[dict]:
    root = ET.fromstring(xml_text)
    return [_parse_bibrecord(el, round_) for el in root.iter() if _local(el.tag) == "bibrecord"]


def search(
    query: str,
    get_text,
    *,
    api_key: str,
    insttoken: str | None = None,
    max_results: int = 500,
    sleep=None,
    round_: int = 1,
) -> list[dict]:
    """Run one Embase query. Raises AuthError (no key / 401 / 403) - the
    caller decides whether to fall back to a manual RIS export."""
    if not api_key:
        raise AuthError("ELSEVIER_API_KEY not set")
    sleep = sleep or time.sleep
    headers = {"X-ELS-APIKey": api_key, "Accept": "application/daas-xml"}
    if insttoken:
        headers["X-ELS-Insttoken"] = insttoken

    records: list[dict] = []
    start = 1
    while len(records) < max_results:
        count = min(PAGE_SIZE, max_results - len(records))
        params = {"query": query, "start": start, "count": count}
        page = parse_search_xml(get_with_retry(get_text, SEARCH_URL, params, headers, sleep=sleep), round_=round_)
        records.extend(page)
        if len(page) < count:
            break
        start += count
        sleep(MIN_INTERVAL)
    return records[:max_results]


def parse_ris(path: str, *, round_: int = 1) -> list[dict]:
    """Manual fallback: an RIS file exported from embase.com."""
    out = []
    for b in parse_ris_text(Path(path).read_text(encoding="utf-8")):
        py = first(b, "PY", "Y1") or ""
        an = first(b, "AN")
        out.append({
            "paper_id": f"EMBASE:{an}" if an else "",
            "title": " ".join(b.get("TI", b.get("T1", []))),
            "abstract": " ".join(b.get("AB", [])) or None,
            "authors": b.get("AU", []),
            "year": int(py[:4]) if py[:4].isdigit() else None,
            "journal": first(b, "JO", "T2", "JF") or "",
            "doi": first(b, "DO"),
            "pmid": first(b, "PM"),
            "pub_type": first(b, "M3"),
            "source": "embase",
            "round": round_,
        })
    return out
