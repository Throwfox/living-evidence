"""Field normalizer: map a verbatim facet label to a canonical vocab code.

Pluggable + fail-OPEN, mirroring tools/extract/verifier.py. The real LLM backend
lives in agent/; tools/ sees only this Protocol. A NormalizerUnreachable leaves
the field uncoded rather than dropping the claim.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable

from living_evidence.tools.normalize.vocab import Vocab


class NormalizerUnreachable(RuntimeError):
    """Raised when the normalization backend cannot be reached (fail-open)."""


@runtime_checkable
class FieldNormalizer(Protocol):
    def normalize(self, label: str, dimension: str, vocab: Vocab) -> dict[str, Any]:
        """Return {"code": str|None, "confidence": float|None, "proposed_new": dict|None}.
        Raise NormalizerUnreachable if the backend is down."""
        ...


class FakeNormalizer:
    """Test normalizer: fixed verdict keyed by label, optional raise set."""

    def __init__(self, by_label: Mapping[str, dict] | None = None,
                 default: dict | None = None, raise_on: set[str] | None = None):
        self._by_label = dict(by_label or {})
        self._default = default or {"code": None, "confidence": 0.0, "proposed_new": None}
        self._raise_on = set(raise_on or ())

    def normalize(self, label: str, dimension: str, vocab: Vocab) -> dict[str, Any]:
        if label in self._raise_on:
            raise NormalizerUnreachable(f"fake raise on {label!r}")
        return dict(self._by_label.get(label, self._default))
