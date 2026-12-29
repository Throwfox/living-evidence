"""Dual-normalizer + tiebreaker (the P1.6->P1.7 accuracy pattern, for coding).

Two independent normalizers (different model families) each map a field label to
a canonical code; on agreement the shared code is returned, on disagreement a
more-capable tiebreaker adjudicates. Implements the tools-layer `FieldNormalizer`
Protocol, so `run_normalize` is unchanged (drop-in for OpenRouterFieldNormalizer).
A reviewer `NormalizerUnreachable` propagates so the pipeline fails OPEN (leaves
the field uncoded).
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from living_evidence.agent.model_call import as_access
from living_evidence.agent.openrouter_judge import _default_post
from living_evidence.agent.openrouter_normalizer import OpenRouterFieldNormalizer
from living_evidence.tools.model_servers import ModelAccess
from living_evidence.tools.normalize.vocab import Vocab


def _avg(a, b):
    present = [c for c in (a, b) if c is not None]
    return sum(present) / len(present) if present else None


_UNCODED = {
    "code": None, "confidence": None, "proposed_new": None,
    "_cacheable": False, "_decision_disposition": "reviewer_disagreement",
}


def _reconcile(va: dict, vb: dict, tiebreak: Callable[[], dict] | None) -> dict:
    """Reconcile two normalizer verdicts. Agreement on a real `code` returns it
    with averaged confidence. Both-None counts as agreement ONLY if the proposed
    new entries also agree (same proposed code, or none) — two reviewers proposing
    DIFFERENT new entries is a real disagreement and defers to the tiebreaker.
    Any disagreement with no tiebreaker returns an uncoded verdict (run_normalize
    then flags it as unmapped)."""
    if va.get("code") == vb.get("code"):
        if va.get("code") is None:
            pa = (va.get("proposed_new") or {}).get("code")
            pb = (vb.get("proposed_new") or {}).get("code")
            if pa and pb and pa != pb:                 # conflicting proposals
                return tiebreak() if tiebreak is not None else dict(_UNCODED)
        return {"code": va.get("code"),
                "confidence": _avg(va.get("confidence"), vb.get("confidence")),
                "proposed_new": va.get("proposed_new") or vb.get("proposed_new")}
    if tiebreak is not None:
        return tiebreak()
    return dict(_UNCODED)


class DualFieldNormalizer:
    prompt_version = "dual-normalizer-v2"
    reconciliation_policy_version = "dual-reconciliation-v2"

    def __init__(self, api_key: str | ModelAccess, a_model: str, b_model: str,
                 tiebreaker_model: str | None = None, tiebreaker_enabled: bool = True,
                 post: Callable[[str, dict, bytes], bytes] = _default_post):
        access = as_access(api_key)
        self._a = OpenRouterFieldNormalizer(access, a_model, post=post)
        self._b = OpenRouterFieldNormalizer(access, b_model, post=post)
        self._tb = (OpenRouterFieldNormalizer(access, tiebreaker_model, post=post)
                    if (tiebreaker_enabled and tiebreaker_model) else None)

    @classmethod
    def from_normalizers(cls, a, b, tiebreaker=None) -> "DualFieldNormalizer":
        """Build from pre-constructed normalizers (tests / custom backends)."""
        self = cls.__new__(cls)
        self._a, self._b, self._tb = a, b, tiebreaker
        return self

    def normalize(self, label: str, dimension: str, vocab: Vocab) -> dict[str, Any]:
        # NormalizerUnreachable from either reviewer propagates -> pipeline fail-OPEN.
        va = self._a.normalize(label, dimension, vocab)
        vb = self._b.normalize(label, dimension, vocab)
        used_tiebreaker: list[dict[str, Any]] = []

        def tiebreak():
            verdict = self._tb.normalize(label, dimension, vocab)
            used_tiebreaker.append(verdict)
            return verdict

        out = _reconcile(va, vb, tiebreak if self._tb else None)
        self._last_component_verdicts = [va, vb, *used_tiebreaker]
        return out
