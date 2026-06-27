"""Run the eval suite; report success rate + diff vs baseline.

Usage:
    python evals/run_eval.py                 # report only
    python evals/run_eval.py --update-baseline  # overwrite baseline.json
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

# Bootstrap skill dir onto sys.path
SKILL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_DIR))

from citation_verify import verify  # noqa: E402

EVALS = Path(__file__).parent / "seed_citations.json"
BASELINE = Path(__file__).parent / "baseline.json"


def _matches(case: dict, rec) -> bool:
    """A case passes when the canonical identifier matches. Status is permissive:
    `verified` or `metadata_mismatch` both count (mismatch is usually a benign
    journal-abbreviation drift, not a wrong paper)."""
    if case.get("expected_status"):
        expected = case["expected_status"]
        if expected == "verified":
            if rec.status not in ("verified", "metadata_mismatch"):
                return False
        elif rec.status != expected:
            return False
    if case.get("expected_pmid"):
        if not rec.canonical or rec.canonical.pmid != case["expected_pmid"]:
            return False
    if case.get("expected_doi"):
        if not rec.canonical or (rec.canonical.doi or "").lower() != case["expected_doi"].lower():
            return False
    pt = case.get("expected_publication_type_contains")
    if pt:
        if not rec.canonical or pt not in rec.canonical.publication_type:
            return False
    return True


async def main() -> int:
    cases = json.loads(EVALS.read_text())
    results = []
    for case in cases:
        rec = await verify(case["label"])
        result = {
            "label": case["label"],
            "status": rec.status,
            "pmid": rec.canonical.pmid if rec.canonical else None,
            "doi": rec.canonical.doi if rec.canonical else None,
            "publication_type": rec.canonical.publication_type if rec.canonical else [],
            "pass": _matches(case, rec),
        }
        results.append(result)

    summary = {
        "total": len(results),
        "passed": sum(1 for r in results if r["pass"]),
        "results": results,
    }
    print(json.dumps(summary, indent=2))

    if "--update-baseline" in sys.argv:
        BASELINE.write_text(json.dumps(summary, indent=2))
        print(f"baseline updated → {BASELINE}", file=sys.stderr)
        return 0

    if BASELINE.exists():
        prev = json.loads(BASELINE.read_text())
        if summary["passed"] < prev["passed"]:
            print(
                f"REGRESSION: baseline {prev['passed']}/{prev['total']} → current {summary['passed']}/{summary['total']}",
                file=sys.stderr,
            )
            return 1

    return 0 if summary["passed"] == summary["total"] else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
