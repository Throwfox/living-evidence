"""Dual-verifier + judge for extraction verification (the dual-extractor pattern).

Two independent verifiers (different model families) each judge the claim against
the source; a third judge adjudicates when they disagree. Implements the
tools-layer ClaimVerifier Protocol. Fail-OPEN: a reviewer VerifierUnreachable
propagates (caller keeps a flagged technical failure); if only the judge is down, the
more-severe of A/B wins (so a flag is not silently dropped).
"""
from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

from living_evidence.agent.model_call import as_access
from living_evidence.agent.openrouter_judge import _default_post
from living_evidence.agent.openrouter_verifier import (
    DISAGREEMENT_RULE, OpenRouterClaimVerifier, _RESPONSE_FORMAT, _claim_brief,
    _request_verdict,
)
from living_evidence.tools.extract.verifier import VerifierUnreachable
from living_evidence.tools.extract.chunks import claim_evidence_context
from living_evidence.tools.model_servers import ModelAccess
from living_evidence.tools.schema.models import Claim

# Worst-first: a disagreement with no judge resolves to the more-severe verdict.
_SEVERITY = {"verified": 0, "unsupported": 1, "mismatch": 2}

_JUDGE_SYSTEM = (
    "Two verifiers (A and B) independently judged whether an extracted CLAIM is "
    "supported by the paper's SOURCE TEXT. Adjudicate. The finding must be what the "
    "source reports for the result the claim's labels describe (this exact "
    "intervention, comparator, outcome, population or subgroup, time point and "
    "analysis); a number the source gives for a different result is a MISMATCH. "
    + DISAGREEMENT_RULE + " Respond with ONLY a JSON "
    "object {\"status\": \"verified\"|\"mismatch\"|\"unsupported\", "
    "\"cause\": \"supported\"|\"source_conflict\"|\"model_error\"|"
    "\"missing_supplement\"|\"qualitative_evidence\"|"
    "\"insufficient_claim_content\"|\"source_not_found\", \"reason\": "
    "\"<short>\", \"source_value\": \"<value or null>\", \"text_value\": "
    "\"<str or null>\", \"other_value\": \"<str or null>\", \"other_source\": "
    "\"<str or null>\"}. A grounded "
    "qualitative finding is verified with cause qualitative_evidence."
)


def _keep_disagreement(chosen: dict[str, Any], *others: dict[str, Any]) -> dict[str, Any]:
    """The chosen verdict, with the paper's two numbers when it or another
    verdict on the same claim reported them. It is a note for a later step, so
    one reader noticing is enough to keep it."""
    if chosen.get("disagreement"):
        return chosen
    for other in others:
        if other.get("disagreement"):
            return {**chosen, "disagreement": other["disagreement"]}
    return chosen


def _public_verdict(verdict: dict[str, Any]) -> dict[str, Any]:
    """Remove local diagnostic metadata before sending a verdict to the judge."""
    return {k: v for k, v in verdict.items() if k != "_meta"}


def _exception_meta(exc: VerifierUnreachable) -> dict[str, Any]:
    return {
        "backend": exc.backend, "model": exc.model, "attempts": exc.attempts,
        "failure_type": exc.failure_type, "call_trace": exc.call_trace,
    }


class DualVerifier:
    def __init__(self, api_key: str | ModelAccess, verifier_a_model: str, verifier_b_model: str,
                 judge_model: str, post: Callable[[str, dict, bytes], bytes] = _default_post,
                 *, max_attempts: int = 2,
                 sleep: Callable[[float], None] = time.sleep):
        self._access = as_access(api_key)
        self._a = OpenRouterClaimVerifier(
            self._access, verifier_a_model, post=post,
            max_attempts=max_attempts, sleep=sleep,
        )
        self._b = OpenRouterClaimVerifier(
            self._access, verifier_b_model, post=post,
            max_attempts=max_attempts, sleep=sleep,
        )
        self._verifier_a_model = verifier_a_model
        self._verifier_b_model = verifier_b_model
        self._judge_model = judge_model
        self._backend = "+".join(dict.fromkeys(
            self._access.backend(model)
            for model in (verifier_a_model, verifier_b_model, judge_model))) + "_dual"
        self._post = post
        self._max_attempts = max_attempts
        self._sleep = sleep

    def verify(self, claim: Claim, source_text: str | None) -> dict[str, Any]:
        try:
            va = self._a.verify(claim, source_text)
        except VerifierUnreachable as exc:
            raise self._combined_failure([("verifier_a", _exception_meta(exc))], exc) from exc
        try:
            vb = self._b.verify(claim, source_text)
        except VerifierUnreachable as exc:
            raise self._combined_failure([
                ("verifier_a", va.get("_meta", {})),
                ("verifier_b", _exception_meta(exc)),
            ], exc) from exc
        if va["status"] == vb["status"] and va.get("cause") == vb.get("cause"):
            return self._with_meta(_keep_disagreement(va, vb), [
                ("verifier_a", va.get("_meta", {})),
                ("verifier_b", vb.get("_meta", {})),
            ])
        try:
            judged = self._judge(claim, source_text, va, vb)
        except VerifierUnreachable as exc:
            # Judge down: take the more-severe verdict (don't drop a flag).
            chosen = va if _SEVERITY[va["status"]] >= _SEVERITY[vb["status"]] else vb
            return self._with_meta(_keep_disagreement(chosen, va, vb), [
                ("verifier_a", va.get("_meta", {})),
                ("verifier_b", vb.get("_meta", {})),
                ("judge", _exception_meta(exc)),
            ], failure_type="judge_unreachable_fallback")
        return self._with_meta(_keep_disagreement(judged, va, vb), [
            ("verifier_a", va.get("_meta", {})),
            ("verifier_b", vb.get("_meta", {})),
            ("judge", judged.get("_meta", {})),
        ])

    def _combined_failure(self, components, cause: VerifierUnreachable
                          ) -> VerifierUnreachable:
        call_trace = []
        attempts = 0
        models = []
        for component, meta in components:
            attempts += int(meta.get("attempts") or 0)
            if meta.get("model"):
                models.append(meta["model"])
            for entry in meta.get("call_trace") or []:
                call_trace.append({**entry, "component": component})
        return VerifierUnreachable(
            f"dual verifier failed: {cause}", backend=self._backend,
            model=" | ".join(models), attempts=attempts,
            failure_type=cause.failure_type, call_trace=call_trace,
        )

    def _with_meta(self, verdict, components, failure_type=None) -> dict[str, Any]:
        call_trace = []
        attempts = 0
        models = []
        for component, meta in components:
            attempts += int(meta.get("attempts") or 0)
            if meta.get("model"):
                models.append(meta["model"])
            for entry in meta.get("call_trace") or []:
                call_trace.append({**entry, "component": component})
        result = _public_verdict(verdict)
        result["_meta"] = {
            "backend": self._backend,
            "model": " | ".join(models),
            "attempts": attempts,
            "failure_type": failure_type,
            "call_trace": call_trace,
        }
        return result

    def _judge(self, claim, source_text, va, vb) -> dict[str, Any]:
        context, context_error = claim_evidence_context(claim, source_text)
        if context_error:
            return {
                "status": "unsupported", "cause": "source_not_found",
                "reason": context_error, "source_value": None,
                "_meta": {"backend": "deterministic_source_anchor", "model": None,
                          "attempts": 0, "failure_type": None, "call_trace": []},
            }
        user = (
            f"CLAIM:\n{_claim_brief(claim)}\n\n"
            f"SOURCE TEXT:\n{context}\n\n"
            f"Verifier A: {json.dumps(_public_verdict(va))}\n"
            f"Verifier B: {json.dumps(_public_verdict(vb))}\n\n"
            "Adjudicate as the specified JSON object."
        )
        payload = {
            "model": self._judge_model,
            "messages": [{"role": "system", "content": _JUDGE_SYSTEM},
                         {"role": "user", "content": user}],
            "temperature": 0,
            "response_format": _RESPONSE_FORMAT,
            "provider": {"require_parameters": True},
        }
        return _request_verdict(
            self._post, self._access, payload, model=self._judge_model,
            max_attempts=self._max_attempts,
            sleep=self._sleep, label="judge",
        )
