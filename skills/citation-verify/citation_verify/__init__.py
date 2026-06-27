"""citation_verify — reusable citation validator."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Optional

from citation_verify import config as _config
from citation_verify.formatters import format_citation
from citation_verify.lint import lint_file as _lint_file_async
from citation_verify.models import (
    CanonicalRecord, CitationQuery, VerificationRecord,
)
from citation_verify.parsers.string_parser import parse_citation_string
from citation_verify.verifier import Verifier

__all__ = [
    "verify", "verify_batch", "lint_file", "format_citation",
    "CitationQuery", "CanonicalRecord", "VerificationRecord",
]
__version__ = "0.2.0"

_verifier_singleton: Optional[Verifier] = None


def _get_verifier() -> Verifier:
    global _verifier_singleton
    if _verifier_singleton is None:
        cache_dir = _config.vault_path() / ".cache" / "citation-verify"
        _verifier_singleton = Verifier(cache_dir=cache_dir)
    return _verifier_singleton


async def verify(citation: str, *, prefer_corrigendum: bool = False) -> VerificationRecord:
    q = parse_citation_string(citation)
    q.prefer_corrigendum = prefer_corrigendum
    return await _get_verifier().verify(q)


async def verify_batch(citations: list[str]) -> list[VerificationRecord]:
    queries = [parse_citation_string(c) for c in citations]
    return await _get_verifier().verify_batch(queries)


async def lint_file(path) -> list:
    return await _lint_file_async(Path(path), verifier=_get_verifier())
