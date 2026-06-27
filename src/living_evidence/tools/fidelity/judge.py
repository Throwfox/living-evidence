"""Headline-fidelity judge contract + offline fake.

Pluggable + fail-OPEN, mirroring tools/normalize/normalizer.py. The real LLM
backend lives in agent/openrouter_fidelity.py; tools/ sees only this Protocol.
A FidelityUnreachable (or a judge returning None) leaves the study unjudged
rather than dropping it.
"""
from __future__ import annotations

from typing import Protocol, runtime_checkable


class FidelityUnreachable(RuntimeError):
    """Raised when the fidelity backend cannot be reached (fail-open)."""


@runtime_checkable
class FidelityJudge(Protocol):
    def judge(self, title: str, abstract: str, claims: list[dict]) -> dict | None:
        """Compare the study's headline (title + abstract) against its full-text
        claims. Return {"headline_claims": [...], "fetched": str|None} or None
        when the backend is unreachable (fail-open)."""
        ...


class FakeFidelityJudge:
    """Test judge: returns a fixed result, or raises, or returns None."""

    def __init__(self, result: dict | None = None, raise_: bool = False):
        self._result = result
        self._raise = raise_

    def judge(self, title: str, abstract: str, claims: list[dict]) -> dict | None:
        if self._raise:
            raise FidelityUnreachable("fake raise")
        return self._result
