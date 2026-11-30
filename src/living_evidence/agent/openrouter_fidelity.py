"""OpenRouter-backed headline-fidelity judge (agent/ layer).

One bounded LLM call: the study title + abstract + its full-text claims ->
decomposed headline claims, each mapped to supporting claim ids with a verdict
(supported|overclaim|unsupported|caveat_omitted) and a rationale. Network via an
injected `post` (testable offline). Network failure raises FidelityUnreachable
(fail-open); an unparseable body returns None.
"""
from __future__ import annotations

import json
from collections.abc import Callable

from living_evidence.agent.openrouter_judge import _default_post, _strip_fences
from living_evidence.tools.fidelity.judge import FidelityUnreachable

_ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"

_SYSTEM = (
    "You audit whether a study's HEADLINE (its title + abstract conclusion) is "
    "faithful to what the study's FULL-TEXT CLAIMS actually support, for a living "
    "evidence synthesis. Use the study's own population, interventions and outcomes; "
    "do not assume a disease area or treatment. Decompose the "
    "headline into its distinct assertions. For each, map it to the provided "
    "full-text claim ids that bear on it (use ONLY ids from the given list; never "
    "invent ids), then assign a verdict:\n"
    "- supported: a full-text claim bears it out (matching direction/magnitude).\n"
    "- overclaim: a full-text claim exists but the headline overstates it "
    "(stronger effect, drops the CI/uncertainty, generalizes population/outcome).\n"
    "- unsupported: no full-text claim supports the assertion.\n"
    "- caveat_omitted: technically supported but the headline omits a material "
    "caveat (subgroup-only, null primary, key limitation).\n"
    "If the full-text was itself only an abstract, still compare title-vs-abstract "
    "framing. Respond with ONLY a JSON object: "
    '{"headline_claims": [{"text": str, "effect": str|null, "direction": str|null, '
    '"population": str|null, "outcome": str|null, "mapped_claim_ids": [str], '
    '"verdict": str, "rationale": str}], "fetched": "full-text"|"abstract"|"mixed"|null}.'
)


def _claims_brief(claims: list[dict]) -> str:
    lines = []
    for c in claims:
        ci = c.get("ci")
        ci_s = f" CI {ci}" if ci else ""
        lines.append(
            f"- {c.get('claim_id')}: P={c.get('population')} I={c.get('intervention')} "
            f"C={c.get('comparator')} O={c.get('outcome')} | "
            f"{c.get('effect')}={c.get('value')}{ci_s} dir={c.get('direction')} "
            f"[{c.get('fetched')}]")
    return "\n".join(lines) or "(no full-text claims)"


class OpenRouterFidelityJudge:
    def __init__(self, api_key: str, model: str,
                 post: Callable[[str, dict, bytes], bytes] = _default_post):
        self._api_key = api_key
        self._model = model
        self._post = post

    def judge(self, title: str, abstract: str, claims: list[dict]) -> dict | None:
        user = (f"TITLE: {title}\n\nABSTRACT: {abstract}\n\n"
                f"FULL-TEXT CLAIMS:\n{_claims_brief(claims)}\n\nReturn the JSON object.")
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
            raise FidelityUnreachable(f"network error: {exc}") from exc
        try:
            data = json.loads(raw)
            content = data["choices"][0]["message"]["content"]
            out = json.loads(_strip_fences(content))
        except (json.JSONDecodeError, KeyError, IndexError, TypeError):
            return None
        if not isinstance(out, dict) or "headline_claims" not in out:
            return None
        return {"headline_claims": out.get("headline_claims", []),
                "fetched": out.get("fetched")}
