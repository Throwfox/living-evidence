"""Extraction verification for the EXTRACT phase. Pluggable, fail-OPEN.

A ClaimVerifier checks an extracted Claim against the paper's source text and
returns a verdict: is the finding supported by the source (preferring tables /
GRADE over prose), are the field quotes grounded, is the claim coherent? The real
LLM backend lives in `agent/`; `tools/` only sees this Protocol. Like the
extractor and relevance judge, verification is fail-OPEN: a VerifierUnreachable
leaves the claim unverified rather than dropping it.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable

from living_evidence.tools.schema.models import Claim


class VerifierUnreachable(RuntimeError):
    """Raised when the verification backend cannot be reached (fail-open)."""

    def __init__(self, message: str, *, backend: str | None = None,
                 model: str | None = None, attempts: int | None = None,
                 failure_type: str | None = None,
                 call_trace: list[dict[str, Any]] | None = None):
        super().__init__(message)
        self.backend = backend
        self.model = model
        self.attempts = attempts
        self.failure_type = failure_type
        self.call_trace = list(call_trace or [])


@runtime_checkable
class ClaimVerifier(Protocol):
    def verify(self, claim: Claim, source_text: str | None) -> dict[str, Any]:
        """Return a verdict dict:
        {"status": "verified"|"mismatch"|"unsupported", "reason": str,
         "source_value": str|None, "_meta": optional diagnostics}.
        Raise VerifierUnreachable if the backend is down.
        """
        ...


class FakeVerifier:
    """Test verifier returning a fixed verdict, optionally keyed by the claim's
    content_key (else claim_id)."""

    def __init__(self, default: dict[str, Any] | None = None,
                 by_key: Mapping[str, dict[str, Any]] | None = None):
        self._default = default or {"status": "verified", "reason": "fake", "source_value": None}
        self._by_key = dict(by_key or {})

    def verify(self, claim: Claim, source_text: str | None) -> dict[str, Any]:
        key = claim.content_key or claim.claim_id
        return dict(self._by_key.get(key, self._default))
