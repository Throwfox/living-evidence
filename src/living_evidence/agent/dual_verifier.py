"""Dual-verifier + judge for extraction verification (the dual-extractor pattern).

Two independent verifiers (different model families) each judge the claim against
the source; a third judge adjudicates when they disagree. Implements the
tools-layer ClaimVerifier Protocol. Fail-OPEN: a reviewer VerifierUnreachable
propagates (caller keeps the claim unverified); if only the judge is down, the
more-severe of A/B wins (so a flag is not silently dropped).
"""
from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from living_evidence.agent.openrouter_extractor import _ENDPOINT, _MAX_TEXT_CHARS
from living_evidence.agent.openrouter_judge import _default_post, _strip_fences
from living_evidence.agent.openrouter_verifier import OpenRouterClaimVerifier, _claim_brief
from living_evidence.tools.extract.verifier import VerifierUnreachable
from living_evidence.tools.schema.models import Claim

# Worst-first: a disagreement with no judge resolves to the more-severe verdict.
_SEVERITY = {"verified": 0, "unsupported": 1, "mismatch": 2}

_JUDGE_SYSTEM = (
    "Two verifiers (A and B) independently judged whether an extracted CLAIM is "
    "supported by the paper's SOURCE TEXT. Adjudicate. Prefer numbers in results / "
    "GRADE tables over prose; a table value contradicting the claim's finding for "
    "this exact intervention/outcome is a MISMATCH. Respond with ONLY a JSON "
    "object {\"status\": \"verified\"|\"mismatch\"|\"unsupported\", \"reason\": "
    "\"<short>\", \"source_value\": \"<value or null>\"}."
)


class DualVerifier:
    def __init__(self, api_key: str, verifier_a_model: str, verifier_b_model: str,
                 judge_model: str, post: Callable[[str, dict, bytes], bytes] = _default_post):
        self._a = OpenRouterClaimVerifier(api_key, verifier_a_model, post=post)
        self._b = OpenRouterClaimVerifier(api_key, verifier_b_model, post=post)
        self._api_key = api_key
        self._judge_model = judge_model
        self._post = post

    def verify(self, claim: Claim, source_text: str | None) -> dict[str, Any]:
        va = self._a.verify(claim, source_text)   # VerifierUnreachable -> fail OPEN
        vb = self._b.verify(claim, source_text)
        if va["status"] == vb["status"]:
            return va
        try:
            return self._judge(claim, source_text, va, vb)
        except VerifierUnreachable:
            # Judge down: take the more-severe verdict (don't drop a flag).
            return va if _SEVERITY[va["status"]] >= _SEVERITY[vb["status"]] else vb

    def _judge(self, claim, source_text, va, vb) -> dict[str, Any]:
        user = (
            f"CLAIM:\n{_claim_brief(claim)}\n\n"
            f"SOURCE TEXT:\n{(source_text or '(none)')[:_MAX_TEXT_CHARS]}\n\n"
            f"Verifier A: {json.dumps(va)}\nVerifier B: {json.dumps(vb)}\n\n"
            "Adjudicate as the specified JSON object."
        )
        payload = json.dumps({
            "model": self._judge_model,
            "messages": [{"role": "system", "content": _JUDGE_SYSTEM},
                         {"role": "user", "content": user}],
            "temperature": 0,
        }).encode()
        headers = {"Authorization": f"Bearer {self._api_key}",
                   "Content-Type": "application/json"}
        try:
            raw = self._post(_ENDPOINT, headers, payload)
        except (OSError, ValueError) as exc:
            raise VerifierUnreachable(f"judge network error: {exc}") from exc
        try:
            verdict = json.loads(_strip_fences(json.loads(raw)["choices"][0]["message"]["content"]))
            status = verdict["status"]
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
            raise VerifierUnreachable(f"unparseable judge response: {exc}") from exc
        if status not in _SEVERITY:
            raise VerifierUnreachable(f"bad status: {status!r}")
        return {"status": status, "reason": verdict.get("reason", ""),
                "source_value": verdict.get("source_value")}
