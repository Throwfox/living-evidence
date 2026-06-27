"""Markdown citation lint pass. V1–V10 rules per DESIGN.md §Markdown Parser + Lint."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from citation_verify.models import CitationQuery, VerificationRecord
from citation_verify.parsers.markdown_parser import (
    parse_markdown_file,
)
from citation_verify.verifier import Verifier
from citation_verify import config as _config


_verifier: Optional[Verifier] = None


async def verify(query: CitationQuery, verifier: Optional[Verifier] = None) -> VerificationRecord:
    global _verifier
    v = verifier or _verifier
    if v is None:
        cache_dir = _config.vault_path() / ".cache" / "citation-verify"
        _verifier = Verifier(cache_dir=cache_dir)
        v = _verifier
    return await v.verify(query)


@dataclass
class LintViolation:
    line: int
    rule: str
    severity: str
    label: str
    message: str


def _label_key(q: CitationQuery) -> str:
    a = q.hints.get("author", "").lower()
    y = str(q.hints.get("year", ""))
    j = q.hints.get("journal", "").lower().strip()
    return f"{a}|{y}|{j}".rstrip("|")


def _has_identifier(q: CitationQuery) -> bool:
    return any(q.hints.get(k) for k in ("pmid", "doi", "nbk_id", "url", "isbn"))


async def lint_file(path: Path, *, verifier: Optional[Verifier] = None) -> list[LintViolation]:
    path = Path(path)
    inline, refs = parse_markdown_file(path)
    violations: list[LintViolation] = []

    # V1 — first appearance must include identifier
    seen_labels: dict[str, CitationQuery] = {}
    for q in inline:
        key = _label_key(q)
        if not key:
            continue
        if key not in seen_labels:
            seen_labels[key] = q
            if not _has_identifier(q):
                violations.append(LintViolation(
                    line=q.source_line or 0, rule="V1", severity="FAIL",
                    label=q.raw,
                    message="first appearance lacks identifier",
                ))

    # Verify everything
    all_queries = inline + refs
    results = await asyncio.gather(*[verify(q, verifier=verifier) for q in all_queries])
    inline_results = list(results[: len(inline)])
    ref_results = list(results[len(inline):])

    # V2 — identifier must resolve
    for q, r in zip(all_queries, results):
        if r.status in ("missing", "stub") and _has_identifier(q):
            violations.append(LintViolation(
                line=q.source_line or 0, rule="V2", severity="FAIL",
                label=q.raw,
                message=f"identifier does not resolve (status: {r.status})",
            ))

    # V3 — same label must resolve to same canonical record
    label_pmids: dict[str, set[str]] = {}
    for q, r in zip(inline, inline_results):
        key = _label_key(q)
        if r.canonical and r.canonical.pmid:
            label_pmids.setdefault(key, set()).add(r.canonical.pmid)
    for key, pmids in label_pmids.items():
        if len(pmids) > 1:
            offending = [q for q in inline if _label_key(q) == key]
            for q in offending:
                violations.append(LintViolation(
                    line=q.source_line or 0, rule="V3", severity="FAIL",
                    label=q.raw,
                    message=f"label resolves to multiple PMIDs: {sorted(pmids)}",
                ))

    # V4 — every ref-list entry must resolve
    for q, r in zip(refs, ref_results):
        if r.status in ("missing", "stub"):
            violations.append(LintViolation(
                line=q.source_line or 0, rule="V4", severity="FAIL",
                label=q.raw,
                message="references entry does not resolve",
            ))

    # V5 — orphan ref-list entries
    if refs:
        inline_pmids = {r.canonical.pmid for r in inline_results if r.canonical and r.canonical.pmid}
        for q, r in zip(refs, ref_results):
            if r.canonical and r.canonical.pmid and r.canonical.pmid not in inline_pmids:
                violations.append(LintViolation(
                    line=q.source_line or 0, rule="V5", severity="WARN",
                    label=q.raw,
                    message="reference not cited inline",
                ))

    # V6 — every inline label resolves to a ref-list entry when refs exist
    if refs:
        ref_label_keys = {_label_key(r) for r in refs}
        for q in inline:
            key = _label_key(q)
            if key and key not in ref_label_keys:
                violations.append(LintViolation(
                    line=q.source_line or 0, rule="V6", severity="FAIL",
                    label=q.raw,
                    message="inline label has no matching reference-list entry",
                ))

    # V7 — mixed numeric and Author-Year citation styles
    has_numeric = any(
        q.raw.startswith("[") and q.raw[1:-1].isdigit()
        for q in inline
    )
    has_author_year = any(
        not (q.raw.startswith("[") and q.raw[1:-1].isdigit())
        for q in inline
    )
    if has_numeric and has_author_year:
        violations.append(LintViolation(
            line=0, rule="V7", severity="FAIL",
            label="(document-level)",
            message="mixed numeric and Author-Year citation styles; pick one",
        ))

    # V8 — retracted publication
    for q, r in zip(inline, inline_results):
        if r.canonical and "Retracted Publication" in r.canonical.publication_type:
            violations.append(LintViolation(
                line=q.source_line or 0, rule="V8", severity="WARN",
                label=q.raw,
                message=f"PMID:{r.canonical.pmid} is a retracted publication",
            ))

    # V9 — corrigendum
    for q, r in zip(inline, inline_results):
        if r.canonical and "Corrigendum" in r.canonical.publication_type:
            violations.append(LintViolation(
                line=q.source_line or 0, rule="V9", severity="WARN",
                label=q.raw,
                message="citation is a corrigendum; check whether original is intended",
            ))

    # V10 — preprint
    for q, r in zip(inline, inline_results):
        if r.canonical and "Preprint" in r.canonical.publication_type:
            violations.append(LintViolation(
                line=q.source_line or 0, rule="V10", severity="WARN",
                label=q.raw,
                message="citation is a preprint; verify peer-reviewed version exists",
            ))

    return violations
