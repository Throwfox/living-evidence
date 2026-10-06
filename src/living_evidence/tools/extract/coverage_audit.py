"""Read-only corpus coverage audit for EXT-001 chunk plans."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from living_evidence.tools.extract.chunks import plan_chunks
from living_evidence.tools.sources.pmc import jats_to_text


def audit_xml_directory(directory: str | Path, *, max_chars: int = 12_000,
                        overlap_chars: int = 1_200,
                        max_chunks: int = 64) -> dict[str, Any]:
    root = Path(directory)
    records: list[dict[str, Any]] = []
    for path in sorted(root.glob("*.xml")):
        try:
            rendered = jats_to_text(path.read_bytes())
            plan = plan_chunks(
                rendered, max_chars=max_chars,
                overlap_chars=overlap_chars, max_chunks=max_chunks)
            records.append({
                "path": str(path), "characters": len(rendered),
                "over_legacy_limit": len(rendered) > 24_000,
                "chunk_count": len(plan.chunks),
                "coverage_complete": plan.coverage_complete,
                "non_whitespace_characters": plan.non_whitespace_characters,
                "covered_non_whitespace_characters": plan.covered_non_whitespace_characters,
                "max_actual_chunk_characters": max(
                    (len(chunk.text) for chunk in plan.chunks), default=0),
                "error": None,
            })
        except (OSError, ValueError) as exc:
            records.append({
                "path": str(path), "characters": None,
                "over_legacy_limit": None, "chunk_count": None,
                "coverage_complete": False, "error": f"{type(exc).__name__}: {exc}",
            })
    successful = [r for r in records if r["error"] is None]
    failures = [r for r in records if r["error"] is not None]
    long_records = [r for r in successful if r["over_legacy_limit"]]
    return {
        "source_directory": str(root),
        "configuration": {"max_chars": max_chars, "overlap_chars": overlap_chars,
                          "max_chunks": max_chunks, "legacy_limit": 24_000},
        "documents": len(records),
        "documents_planned": len(successful),
        "documents_failed": len(failures),
        "documents_over_legacy_limit": len(long_records),
        "documents_complete": sum(r["coverage_complete"] for r in successful),
        "long_documents_complete": sum(r["coverage_complete"] for r in long_records),
        "total_rendered_characters": sum(r["characters"] for r in successful),
        "total_chunks": sum(r["chunk_count"] for r in successful),
        "max_document_characters": max((r["characters"] for r in successful), default=0),
        "max_chunks_per_document": max((r["chunk_count"] for r in successful), default=0),
        "status": "pass" if successful and not failures and all(
            r["coverage_complete"] for r in successful) else "fail",
        "records": records,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("directory")
    parser.add_argument("--output")
    parser.add_argument("--max-chars", type=int, default=12_000)
    parser.add_argument("--overlap-chars", type=int, default=1_200)
    parser.add_argument("--max-chunks", type=int, default=64)
    args = parser.parse_args(argv)
    result = audit_xml_directory(
        args.directory, max_chars=args.max_chars,
        overlap_chars=args.overlap_chars, max_chunks=args.max_chunks)
    rendered = json.dumps(result, indent=2, ensure_ascii=False) + "\n"
    if args.output:
        Path(args.output).write_text(rendered, encoding="utf-8")
    else:
        print(rendered, end="")
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
