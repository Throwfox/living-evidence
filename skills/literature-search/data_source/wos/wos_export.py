#!/usr/bin/env python3
"""wos_export.py - CLI shim over lit_search.sources.wos.parse_export (kept so the
guide's direct-script usage still works). Prefer `scripts/cli.py wos-parse`.

Usage:
    python wos_export.py --input savedrecs.ris --output wos_records.json
    python wos_export.py --input wos_export.json --output wos_records.json
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from lit_search.sources import wos  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Parse WoS export to common record format")
    parser.add_argument("--input", required=True, help="WoS export file (.ris or .json)")
    parser.add_argument("--output", required=True, help="Output JSON file path")
    args = parser.parse_args()
    records = wos.parse_export(args.input)
    Path(args.output).write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Parsed {len(records)} records -> {args.output}", file=sys.stderr)


if __name__ == "__main__":
    main()
