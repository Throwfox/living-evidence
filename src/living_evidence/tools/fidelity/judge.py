"""What settles the numbers code cannot: the contract and an offline fake.

Pluggable + fail-OPEN, mirroring tools/normalize/normalizer.py. The real LLM backend lives
in agent/openrouter_fidelity.py; tools/ sees only this Protocol. A FidelityUnreachable (or
a judge returning None) leaves those numbers "not settled" rather than guessing.
"""
from __future__ import annotations

from typing import Protocol, runtime_checkable


class FidelityUnreachable(RuntimeError):
    """Raised when the fidelity backend cannot be reached (fail-open)."""


@runtime_checkable
class FidelityJudge(Protocol):
    def settle(self, title: str, abstract: str, numbers: list[dict], claims: list[dict]) -> list[dict] | None:
        """For each of `numbers` (from the title and abstract, see fidelity/numbers.py) what it
        is and which findings report the same result, whether or not with the same value:
        [{"n", "is": "result"|"one_group"|"other", "claim_ids": [...], "note"}], or None."""
        ...


class FakeFidelityJudge:
    """Test judge: returns fixed answers, or raises, or returns None."""

    def __init__(self, result: list[dict] | None = None, raise_: bool = False):
        self._result = result
        self._raise = raise_

    def settle(self, title: str, abstract: str, numbers: list[dict], claims: list[dict]) -> list[dict] | None:
        if self._raise:
            raise FidelityUnreachable("fake raise")
        return self._result
