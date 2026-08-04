#!/usr/bin/env python3
"""
embase_search.py — Search Embase via Elsevier REST API or parse a manual RIS export.

Usage (API):
    python embase_search.py --query "..." --max-results 500 --output records.json

Usage (manual RIS fallback):
    python embase_search.py --ris export.ris --output records.json

Environment:
    ELSEVIER_API_KEY   — required for API mode
    ELSEVIER_INSTTOKEN — optional; enables full abstract access for institutional subscribers
"""

import argparse
import json
import os
import re
import sys

import requests

_BASE_URL = "https://api.elsevier.com/content/embase/article"
_PAGE_SIZE = 25  # API hard limit


def _build_headers() -> dict:
    api_key = os.environ.get("ELSEVIER_API_KEY", "")
    if not api_key:
        print("ERROR: ELSEVIER_API_KEY not set.", file=sys.stderr)
        sys.exit(1)
    headers = {"Accept": "application/json", "X-ELS-APIKey": api_key}
    insttoken = os.environ.get("ELSEVIER_INSTTOKEN", "")
    if insttoken:
        headers["X-ELS-Insttoken"] = insttoken
    return headers


def _parse_entry(entry: dict) -> dict:
    authors = []
    for a in entry.get("authors", []) or []:
        last = a.get("surname", "")
        first = a.get("given-name", "")
        initials = a.get("initials", "")
        name = f"{last} {initials or first}".strip() if last else ""
        if name:
            authors.append(name)

    year = None
    date_str = entry.get("prism:coverDate", entry.get("date", ""))
    if date_str and str(date_str)[:4].isdigit():
        year = int(str(date_str)[:4])

    embase_id = entry.get("dc:identifier", entry.get("embase_id", ""))
    pmid = entry.get("pubmed-id", entry.get("pmid"))

    return {
        "paper_id": f"EMBASE:{embase_id}" if embase_id else "",
        "title": entry.get("dc:title", entry.get("title", "")),
        "abstract": entry.get("dc:description", entry.get("abstract", "")),
        "authors": authors,
        "year": year,
        "journal": entry.get("prism:publicationName", entry.get("source", {}).get("title", "")),
        "doi": entry.get("prism:doi", entry.get("doi")),
        "pmid": str(pmid) if pmid else None,
        "source": "embase",
        "round": 1,
    }


def search_api(query: str, max_results: int) -> list[dict]:
    headers = _build_headers()
    records = []
    offset = 0

    while offset < max_results:
        params = {"query": query, "count": _PAGE_SIZE, "start": offset}
        resp = requests.get(_BASE_URL, headers=headers, params=params, timeout=30)

        if resp.status_code in (401, 403):
            print(
                "AUTH_FAIL: Embase API authorization failed. "
                "Check ELSEVIER_API_KEY and ELSEVIER_INSTTOKEN. "
                "Fallback: export results manually from embase.com as RIS and use --ris.",
                file=sys.stderr,
            )
            return records

        resp.raise_for_status()
        data = resp.json()
        batch = (
            data.get("embase-article-search-results", {}).get("results", [])
            or data.get("results", [])
            or []
        )
        if not batch:
            break

        for entry in batch:
            records.append(_parse_entry(entry))
            if len(records) >= max_results:
                break

        offset += _PAGE_SIZE
        if len(records) >= max_results:
            break

    return records


def parse_ris(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        content = f.read()

    records = []
    for block in re.split(r"\nER\s*-?\s*\n", content):
        if not block.strip():
            continue
        fields: dict[str, list[str]] = {}
        for line in block.splitlines():
            m = re.match(r"^([A-Z][A-Z0-9])\s*-\s*(.*)$", line)
            if m:
                tag, value = m.group(1), m.group(2).strip()
                fields.setdefault(tag, []).append(value)

        year = None
        for py_val in fields.get("PY", fields.get("Y1", [])):
            if str(py_val)[:4].isdigit():
                year = int(str(py_val)[:4])
                break

        embase_id = next(iter(fields.get("AN", [])), "")
        pmid = next(iter(fields.get("PM", [])), None)

        records.append({
            "paper_id": f"EMBASE:{embase_id}" if embase_id else "",
            "title": " ".join(fields.get("TI", [])),
            "abstract": " ".join(fields.get("AB", [])),
            "authors": fields.get("AU", []),
            "year": year,
            "journal": next(iter(fields.get("JO", fields.get("T2", []))), ""),
            "doi": next(iter(fields.get("DO", [])), None),
            "pmid": pmid,
            "source": "embase",
            "round": 1,
        })

    return records


def main():
    parser = argparse.ArgumentParser(description="Search Embase API or parse RIS export")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--query", help="Embase query string (API mode)")
    group.add_argument("--ris", help="Path to manually exported RIS file (fallback mode)")
    parser.add_argument("--max-results", type=int, default=500, help="Max records to fetch (API mode)")
    parser.add_argument("--output", required=True, help="Output JSON file path")
    args = parser.parse_args()

    if args.ris:
        records = parse_ris(args.ris)
        print(f"Parsed {len(records)} records from RIS.", file=sys.stderr)
    else:
        records = search_api(args.query, args.max_results)
        print(f"Retrieved {len(records)} records from Embase API.", file=sys.stderr)

    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(records, f, indent=2, ensure_ascii=False)

    print(f"Saved → {args.output}", file=sys.stderr)


if __name__ == "__main__":
    main()
