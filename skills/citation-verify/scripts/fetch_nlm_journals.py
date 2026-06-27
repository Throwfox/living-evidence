#!/usr/bin/env python3
"""Fetch and parse NLM's full J_Medline journal abbreviation table."""
from __future__ import annotations

import json
from datetime import datetime, UTC
from pathlib import Path
from urllib.request import urlopen

SOURCE_URL = "https://ftp.ncbi.nlm.nih.gov/pubmed/J_Medline.txt"
ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "citation_verify" / "journals_nlm.json"


def _parse_records(text: str) -> list[dict[str, str]]:
    records: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("---"):
            if current:
                canonical = current.get("IsoAbbr") or current.get("MedAbbr")
                full = current.get("JournalTitle")
                if canonical and full:
                    records.append({
                        "canonical": canonical.lower(),
                        "full": full,
                        "med_abbr": current.get("MedAbbr", ""),
                        "issn": current.get("ISSN (Print)") or current.get("ISSN (Online)", ""),
                    })
                current = {}
            continue
        if ":" in line:
            key, value = line.split(":", 1)
            current[key.strip()] = value.strip()
    if current:
        canonical = current.get("IsoAbbr") or current.get("MedAbbr")
        full = current.get("JournalTitle")
        if canonical and full:
            records.append({
                "canonical": canonical.lower(),
                "full": full,
                "med_abbr": current.get("MedAbbr", ""),
                "issn": current.get("ISSN (Print)") or current.get("ISSN (Online)", ""),
            })
    return records


def main() -> int:
    with urlopen(SOURCE_URL, timeout=60) as resp:
        text = resp.read().decode("utf-8", errors="replace")
    payload = {
        "generated_at": datetime.now(UTC).isoformat(),
        "source_url": SOURCE_URL,
        "journals": _parse_records(text),
    }
    OUTPUT.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {len(payload['journals'])} journals to {OUTPUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
