#!/usr/bin/env python3
"""embase_search.py - CLI shim over lit_search.sources.embase (kept so the guide's
direct-script usage still works). Prefer `scripts/cli.py search --source embase`.

Keys: ELSEVIER_API_KEY (required for --query), ELSEVIER_INSTTOKEN (optional) -
from the environment, else from skills/literature-search/.env.
"""
import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from lit_search.env import SKILL_ENV_PATH, load_env_file  # noqa: E402
from lit_search.http import AuthError, urllib_get_text  # noqa: E402
from lit_search.sources import embase  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Search Embase API or parse RIS export")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--query", help="Embase query string (API mode)")
    group.add_argument("--ris", help="Path to manually exported RIS file (fallback mode)")
    parser.add_argument("--max-results", type=int, default=500)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    if args.ris:
        records = embase.parse_ris(args.ris)
    else:
        load_env_file(SKILL_ENV_PATH)
        try:
            records = embase.search(args.query, urllib_get_text,
                                    api_key=os.environ.get("ELSEVIER_API_KEY", ""),
                                    insttoken=os.environ.get("ELSEVIER_INSTTOKEN"),
                                    max_results=args.max_results)
        except AuthError as e:
            sys.exit(f"AUTH_FAIL: {e}. Fallback: export RIS from embase.com and re-run with --ris.")
    Path(args.output).write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"{len(records)} records -> {args.output}", file=sys.stderr)


if __name__ == "__main__":
    main()
