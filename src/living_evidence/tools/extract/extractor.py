"""Claim extraction for the EXTRACT phase. Pluggable, fail-OPEN.

A ClaimExtractor turns a study's full text (or abstract) into a list of claim
drafts, grain = one atomic contrast/time/analysis-specific estimate. Each draft is a plain dict whose
fields carry a value plus a supporting `quote` and `confidence`; a field the
extractor could not ground is left null (a signal, not a failure). Per-field
human-review markers ride in `_review` (list of field names). The real LLM
backend lives in `agent/`; `tools/` only sees this Protocol.

Like the relevance judge, extraction is fail-OPEN: when the backend is
unreachable the caller keeps the study unextracted (marked) rather than dropping
it. The draft shape (not the Claim model) is the contract here so the
claim-builder in the pipeline owns the mapping to schema nodes.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Protocol, runtime_checkable


class ExtractorUnreachable(RuntimeError):
    """Raised when the claim extractor backend cannot be reached (fail-open)."""


@runtime_checkable
class ClaimExtractor(Protocol):
    def extract(self, full_text: str | None, scope: str | None,
                title: str | None, study_type: str | None = None) -> list[dict[str, Any]]:
        """Return a list of claim-draft dicts (one per atomic estimate).

        `study_type` (the classified design tier) lets the backend specialize its
        prompt (case_report / synthesis / primary). Raise ExtractorUnreachable if
        the backend is down.
        """
        ...


class FakeExtractor:
    """Test extractor returning a fixed list of claim drafts (optionally keyed
    by title). Used to drive the pipeline offline."""

    def __init__(self, drafts: Sequence[dict[str, Any]] | None = None,
                 by_title: Mapping[str, Sequence[dict[str, Any]]] | None = None):
        self._drafts = list(drafts or [])
        self._by_title = {k: list(v) for k, v in (by_title or {}).items()}

    def extract(self, full_text: str | None, scope: str | None,
                title: str | None, study_type: str | None = None) -> list[dict[str, Any]]:
        if title is not None and title in self._by_title:
            return [dict(d) for d in self._by_title[title]]
        return [dict(d) for d in self._drafts]
