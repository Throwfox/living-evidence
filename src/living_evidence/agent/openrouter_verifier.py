"""OpenRouter-backed extraction verifier (agent/ layer).

One bounded LLM call: given an extracted claim + the paper's source text, decide
whether the claim's finding/quotes are supported by the source (preferring
results/GRADE tables over prose). Network via an injected `post` so it is testable
offline. Any failure raises VerifierUnreachable so the pipeline fails OPEN.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from living_evidence.agent.openrouter_extractor import _ENDPOINT, _MAX_TEXT_CHARS
from living_evidence.agent.openrouter_judge import _default_post, _strip_fences
from living_evidence.tools.extract.verifier import VerifierUnreachable
from living_evidence.tools.schema.models import Claim

_SYSTEM = (
    "You are an adversarial verifier for an evidence-synthesis extraction. Given a "
    "CLAIM extracted from a paper and the paper's SOURCE TEXT, decide whether the "
    "claim is supported by the source. Check: (1) every field quote is a verbatim "
    "(or near-verbatim) span of the source; (2) the finding (effect/value/CI) "
    "matches what the source reports — PREFER numbers in results tables and the "
    "GRADE summary-of-findings table over prose; if a table gives a different "
    "value for this exact intervention/outcome, that is a MISMATCH; (3) the claim "
    "is coherent — a real, specific intervention and outcome from THIS study, not "
    "an estimate the paper merely cites from other work. Actively try to find a "
    "number in the source that contradicts the claim's finding. Respond with ONLY "
    "a JSON object: {\"status\": \"verified\"|\"mismatch\"|\"unsupported\", "
    "\"reason\": \"<short>\", \"source_value\": \"<the value the source actually "
    "supports, or null>\"}. mismatch = source contradicts; unsupported = not "
    "findable in the source; verified = grounded."
)


def _claim_brief(c: Claim) -> str:
    def f(x):
        return f"{x.label!r} (quote: {x.quote!r})" if x else "null"
    fn = c.finding
    finding = (f"{fn.effect} {fn.value} ci={fn.ci} (quote: {fn.quote!r})"
               if fn else "null")
    brief = (f"intervention={f(c.intervention)}\ncomparator={f(c.comparator)}\n"
             f"outcome={f(c.outcome)}\npopulation={f(c.population)}\nfinding={finding}")
    if c.grade is not None:
        g = c.grade
        brief += (f"\nGRADE: certainty={g.overall_certainty}; "
                  f"n_studies={g.n_studies}; n_participants={g.n_participants}")
    if c.rwe is not None:
        r = c.rwe
        cnt = r.counts
        brief += (f"\nRWE: data_source={r.data_source_name}; "
                  f"adjustment={r.confounding_adjustment_method}; "
                  f"n_events={cnt.n_events if cnt else None}")
    return brief


class OpenRouterClaimVerifier:
    def __init__(self, api_key: str, model: str,
                 post: Callable[[str, dict, bytes], bytes] = _default_post):
        self._api_key = api_key
        self._model = model
        self._post = post

    def verify(self, claim: Claim, source_text: str | None) -> dict[str, Any]:
        user = (
            f"CLAIM:\n{_claim_brief(claim)}\n\n"
            f"SOURCE TEXT:\n{(source_text or '(none)')[:_MAX_TEXT_CHARS]}\n\n"
            "Verify the claim against the source as the specified JSON object."
        )
        payload = json.dumps({
            "model": self._model,
            "messages": [{"role": "system", "content": _SYSTEM},
                         {"role": "user", "content": user}],
            "temperature": 0,
        }).encode()
        headers = {"Authorization": f"Bearer {self._api_key}",
                   "Content-Type": "application/json"}
        try:
            raw = self._post(_ENDPOINT, headers, payload)
        except (OSError, ValueError) as exc:
            raise VerifierUnreachable(f"network error: {exc}") from exc
        try:
            data = json.loads(raw)
            verdict = json.loads(_strip_fences(data["choices"][0]["message"]["content"]))
            status = verdict["status"]
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
            raise VerifierUnreachable(f"unparseable verifier response: {exc}") from exc
        if status not in ("verified", "mismatch", "unsupported"):
            raise VerifierUnreachable(f"bad status: {status!r}")
        return {"status": status, "reason": verdict.get("reason", ""),
                "source_value": verdict.get("source_value")}
