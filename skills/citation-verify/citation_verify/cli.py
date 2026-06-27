"""cite-verify CLI."""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from citation_verify import (
    format_citation, verify, verify_batch, lint_file,
)
from citation_verify.formatters import _STYLES


def _record_to_dict(rec, style: str) -> dict:
    canonical = rec.canonical
    d = {
        "status": rec.status,
        "pmid": canonical.pmid if canonical else None,
        "doi": canonical.doi if canonical else None,
        "nbk_id": canonical.nbk_id if canonical else None,
        "title": canonical.title if canonical else None,
        "authors": canonical.authors if canonical else [],
        "journal": canonical.journal if canonical else None,
        "year": canonical.year if canonical else None,
        "volume": canonical.volume if canonical else None,
        "issue": canonical.issue if canonical else None,
        "pages": canonical.pages if canonical else None,
        "publication_type": canonical.publication_type if canonical else [],
        "source_of_truth": rec.source_of_truth,
        "confidence": rec.confidence,
        "cache_hit": rec.cache_hit,
        "warnings": rec.warnings,
        "diff": rec.diff,
        "formatted": {style: format_citation(canonical, style=style)} if canonical else {},
    }
    return d


def _build_parser() -> argparse.ArgumentParser:
    """Build subcommand-only parser. The non-subcommand top-level parser is
    built inline in main() (it omits the citation positional to avoid argparse
    conflict where the positional swallows the subcommand name)."""
    p = argparse.ArgumentParser(prog="cite-verify")
    p.add_argument("--style", default="nlm", choices=list(_STYLES.keys()))

    sub = p.add_subparsers(dest="cmd")
    lint = sub.add_parser("lint")
    lint.add_argument("path")
    lint.add_argument("--format", choices=["report", "json"], default="report")

    cache = sub.add_parser("cache")
    cache.add_argument("op", choices=["stats", "prune", "invalidate", "export"])
    cache.add_argument("--key", help="cache_key for invalidate")
    cache.add_argument("--out", help="path for export")
    return p


async def _run_single(citation: str, style: str, prefer_corrigendum: bool) -> int:
    rec = await verify(citation, prefer_corrigendum=prefer_corrigendum)
    print(json.dumps(_record_to_dict(rec, style), indent=2))
    return 0


async def _run_batch(source: str, style: str) -> int:
    if source == "-":
        lines = [ln.strip() for ln in sys.stdin if ln.strip()]
    else:
        lines = [ln.strip() for ln in Path(source).read_text().splitlines() if ln.strip()]
    results = await verify_batch(lines)
    print(json.dumps([_record_to_dict(r, style) for r in results], indent=2))
    return 0


async def _run_lint(path: str, fmt: str) -> int:
    violations = await lint_file(path)
    if fmt == "json":
        print(json.dumps([v.__dict__ for v in violations], indent=2))
    else:
        fails = [v for v in violations if v.severity == "FAIL"]
        warns = [v for v in violations if v.severity == "WARN"]
        print(f"{path}: {len(fails)} violations, {len(warns)} warnings")
        for v in violations:
            print(f"  L{v.line} {v.rule:<3} [{v.severity}] {v.label}: {v.message}")
    return 1 if any(v.severity == "FAIL" for v in violations) else 0


async def _run_cache(op: str, key: str | None, out: str | None) -> int:
    from citation_verify import config
    from citation_verify.cache import CitationCache
    cache = CitationCache(config.vault_path() / ".cache" / "citation-verify" / "cache.db")
    await cache.init()
    if op == "stats":
        print(json.dumps(await cache.stats(), indent=2))
    elif op == "prune":
        deleted = await cache.prune_stale()
        print(f"deleted {deleted} stale rows")
    elif op == "invalidate":
        if not key:
            print("--key required", file=sys.stderr)
            return 2
        ok = await cache.invalidate(key)
        print("invalidated" if ok else "no such key")
    elif op == "export":
        if not out:
            print("--out required", file=sys.stderr)
            return 2
        import aiosqlite
        async with aiosqlite.connect(cache.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM records") as cur:
                rows = [dict(r) for r in await cur.fetchall()]
        Path(out).write_text(json.dumps(rows, indent=2))
        print(f"exported {len(rows)} rows to {out}")
    return 0


_SUBCOMMANDS = {"lint", "cache"}


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]

    # If first non-flag argument is a known subcommand, delegate to full parser.
    # Otherwise, strip subparsers and parse flags+citation only, so that citation
    # strings like "PMID:38564681" don't conflict with the subparser positional.
    first_positional = next(
        (a for a in argv if not a.startswith("-")), None
    )

    parser = _build_parser()

    if first_positional in _SUBCOMMANDS:
        try:
            args = parser.parse_args(argv)
        except SystemExit as e:
            return e.code if isinstance(e.code, int) else 2
        if args.cmd == "lint":
            return asyncio.run(_run_lint(args.path, args.format))
        if args.cmd == "cache":
            return asyncio.run(_run_cache(args.op, getattr(args, "key", None), getattr(args, "out", None)))
        parser.print_help()
        return 2

    # Non-subcommand path: build a simpler parser without subparsers.
    p2 = argparse.ArgumentParser(prog="cite-verify", add_help=True)
    p2.add_argument("citation", nargs="?", help="single citation string")
    p2.add_argument("--batch", metavar="FILE",
                    help="file with one citation per line; '-' for stdin")
    p2.add_argument("--markdown", metavar="DOC",
                    help="parse + verify a markdown document")
    p2.add_argument("--style", default="nlm", choices=list(_STYLES.keys()))
    p2.add_argument("--no-cache", action="store_true")
    p2.add_argument("--prefer-corrigendum", action="store_true")
    p2.add_argument("--verbose", action="store_true")

    try:
        args = p2.parse_args(argv)
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 2

    if args.batch:
        return asyncio.run(_run_batch(args.batch, args.style))
    if args.markdown:
        return asyncio.run(_run_lint(args.markdown, "report"))
    if args.citation:
        return asyncio.run(_run_single(args.citation, args.style, args.prefer_corrigendum))
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
