"""Web of Science source adapter - Clarivate WoS Starter API + export fallback.

HTTP is injected (`get_json(url, params, headers) -> dict`). The Starter API
returns no abstracts; run `cli.py backfill-abstracts` before screening (see
SKILL.md Phase - Screen). When there's no API key, a browser export from
webofscience.com (RIS / JSON) is parsed by `parse_export` instead.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from lit_search.http import AuthError, get_with_retry
from lit_search.sources.ris import first, parse_ris_text

STARTER_URL = "https://api.clarivate.com/apis/wos-starter/v1/documents"
PAGE_SIZE = 50           # Starter API maximum `limit`
MIN_INTERVAL = 0.25      # institutional plan allows ~5 req/s


def _wos_id(uid) -> str:
    uid = str(uid or "").strip()
    if not uid:
        return ""
    return uid if uid.startswith("WOS:") else f"WOS:{uid}"


def _year(value) -> int | None:
    s = str(value or "")
    return int(s[:4]) if s[:4].isdigit() else None


def parse_starter_hits(data: dict, *, round_: int = 1) -> list[dict]:
    out = []
    for hit in data.get("hits") or []:
        ids = hit.get("identifiers") or {}
        src = hit.get("source") or {}
        authors = [a.get("displayName") or a.get("wosStandard")
                   for a in (hit.get("names") or {}).get("authors") or []]
        pmid = ids.get("pmid")
        out.append({
            "paper_id": _wos_id(hit.get("uid")),
            "title": hit.get("title", ""),
            "abstract": None,
            "authors": [a for a in authors if a],
            "year": _year(src.get("publishYear")),
            "journal": src.get("sourceTitle", ""),
            "doi": ids.get("doi"),
            "pmid": str(pmid) if pmid else None,
            "pub_type": ", ".join(hit.get("types") or []) or None,
            "source": "wos",
            "round": round_,
        })
    return out


def search(
    query: str,
    get_json,
    *,
    api_key: str,
    db: str = "WOS",
    max_results: int = 500,
    sleep=None,
    round_: int = 1,
) -> list[dict]:
    """Run one WoS advanced-search query (TS=/PY=/DT= tags). Raises AuthError."""
    if not api_key:
        raise AuthError("WOS_STARTER_API_KEY not set")
    sleep = sleep or time.sleep
    headers = {"X-ApiKey": api_key, "Accept": "application/json"}
    records: list[dict] = []
    page = 1
    while len(records) < max_results:
        params = {"q": query, "db": db, "limit": PAGE_SIZE, "page": page}
        data = get_with_retry(get_json, STARTER_URL, params, headers, sleep=sleep)
        hits = parse_starter_hits(data, round_=round_)
        records.extend(hits)
        total = int((data.get("metadata") or {}).get("total", 0) or 0)
        if not hits or page * PAGE_SIZE >= total:
            break
        page += 1
        sleep(MIN_INTERVAL)
    return records[:max_results]


def _parse_json_export(path: str, round_: int) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    items = data if isinstance(data, list) else data.get("records", [])
    out = []
    for item in items:
        authors = []
        for a in item.get("AU", item.get("authors", [])) or []:
            authors.append(a if isinstance(a, str) else a.get("full_name", a.get("name", "")))
        pmid = item.get("PM", item.get("pmid"))
        out.append({
            "paper_id": _wos_id(item.get("UT", item.get("ut"))),
            "title": item.get("TI", item.get("title", "")),
            "abstract": item.get("AB", item.get("abstract")) or None,
            "authors": [a for a in authors if a],
            "year": _year(item.get("PY", item.get("publication_year"))),
            "journal": item.get("SO", item.get("source_title", "")),
            "doi": item.get("DI", item.get("doi")),
            "pmid": str(pmid) if pmid else None,
            "pub_type": item.get("DT"),
            "source": "wos",
            "round": round_,
        })
    return out


def _parse_ris_export(path: str, round_: int) -> list[dict]:
    out = []
    for b in parse_ris_text(Path(path).read_text(encoding="utf-8")):
        out.append({
            "paper_id": _wos_id(first(b, "AN", "UT")),   # WoS RIS puts the accession in AN
            "title": " ".join(b.get("TI", b.get("T1", []))),
            "abstract": " ".join(b.get("AB", [])) or None,
            "authors": b.get("AU", []),
            "year": _year(first(b, "PY", "Y1")),
            "journal": first(b, "T2", "SO", "JO") or "",
            "doi": first(b, "DO", "DI"),
            "pmid": first(b, "PM"),
            "pub_type": first(b, "M3"),
            "source": "wos",
            "round": round_,
        })
    return out


def parse_export(path: str, *, round_: int = 1) -> list[dict]:
    """Manual fallback: a webofscience.com export (.ris, or .json)."""
    return _parse_ris_export(path, round_) if path.lower().endswith(".ris") else _parse_json_export(path, round_)
