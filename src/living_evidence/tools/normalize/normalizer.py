"""Field normalizer: map a verbatim facet label to a canonical vocab code.

Pluggable + fail-OPEN, mirroring tools/extract/verifier.py. The real LLM backend
lives in agent/; tools/ sees only this Protocol. A NormalizerUnreachable leaves
the field uncoded rather than dropping the claim.
"""
from __future__ import annotations

from collections.abc import Mapping
import hashlib
import json
from typing import Any, Protocol, runtime_checkable

from living_evidence.tools.normalize.vocab import Vocab


class NormalizerUnreachable(RuntimeError):
    """A classified technical normalization failure.

    Backends may keep raising this exception with only a message.  The resilient
    runner enriches those legacy instances with the fields below before it writes
    the per-field audit ledger.
    """

    def __init__(self, message: str, *, failure_type: str = "backend_unreachable",
                 retryable: bool = True, backend: str | None = None,
                 model: str | None = None, role: str | None = None,
                 prompt_version: str | None = None, attempts: int | None = None):
        super().__init__(message)
        self.failure_type = failure_type
        self.retryable = retryable
        self.backend = backend
        self.model = model
        self.role = role
        self.prompt_version = prompt_version
        self.attempts = attempts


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
        self.cache_identity = hashlib.sha256(json.dumps({
            "by_label": self._by_label, "default": self._default,
            "raise_on": sorted(self._raise_on),
        }, sort_keys=True, default=str).encode("utf-8")).hexdigest()

    def normalize(self, label: str, dimension: str, vocab: Vocab) -> dict[str, Any]:
        if label in self._raise_on:
            raise NormalizerUnreachable(f"fake raise on {label!r}")
        return dict(self._by_label.get(label, self._default))
