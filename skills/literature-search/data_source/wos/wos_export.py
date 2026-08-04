#!/usr/bin/env python3
"""
wos_export.py — Parse Web of Science exported JSON or RIS into common record format.

Usage:
    python wos_export.py --input wos_export.json --output wos_records.json
    python wos_export.py --input wos_export.ris  --output wos_records.json
"""

import argparse
import json
import re
import sys


def parse_json_export(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)

    records = []
    for item in data if isinstance(data, list) else data.get("records", []):
        uid = item.get("UT", item.get("ut", ""))
        paper_id = f"WOS:{uid}" if uid and not uid.startswith("WOS:") else uid

        authors = []
        for a in item.get("AU", item.get("authors", [])) or []:
            if isinstance(a, str):
                authors.append(a)
            elif isinstance(a, dict):
                authors.append(a.get("full_name", a.get("name", "")))

        year = None
        py = item.get("PY", item.get("publication_year", ""))
        if str(py)[:4].isdigit():
            year = int(str(py)[:4])

        records.append({
            "paper_id": paper_id,
            "title": item.get("TI", item.get("title", "")),
            "abstract": item.get("AB", item.get("abstract", "")),
            "authors": authors,
            "year": year,
            "journal": item.get("SO", item.get("source_title", "")),
            "doi": item.get("DI", item.get("doi")),
            "pmid": item.get("PM", item.get("pmid")),
            "source": "wos",
            "round": 1,
        })
    return records


def parse_ris_export(path: str) -> list[dict]:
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

        uid = next(iter(fields.get("UT", [])), "")
        paper_id = f"WOS:{uid}" if uid and not uid.startswith("WOS:") else uid

        year = None
        for py_val in fields.get("PY", []):
            if py_val[:4].isdigit():
                year = int(py_val[:4])
                break

        records.append({
            "paper_id": paper_id,
            "title": " ".join(fields.get("TI", [])),
            "abstract": " ".join(fields.get("AB", [])),
            "authors": fields.get("AU", []),
            "year": year,
            "journal": next(iter(fields.get("SO", [])), ""),
            "doi": next(iter(fields.get("DO", fields.get("DI", []))), None),
            "pmid": next(iter(fields.get("PM", [])), None),
            "source": "wos",
            "round": 1,
        })
    return records


def main():
    parser = argparse.ArgumentParser(description="Parse WoS export to common record format")
    parser.add_argument("--input", required=True, help="WoS export file (.json or .ris)")
    parser.add_argument("--output", required=True, help="Output JSON file path")
    args = parser.parse_args()

    if args.input.endswith(".ris"):
        records = parse_ris_export(args.input)
    else:
        records = parse_json_export(args.input)

    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(records, f, indent=2, ensure_ascii=False)

    print(f"Parsed {len(records)} records → {args.output}", file=sys.stderr)


if __name__ == "__main__":
    main()
