"""OpenRouter-backed side of the completeness check (agent/ layer).

`settle`: numbers from a study's title and abstract that code could not match alone, with
the study's findings -> for each number whether it is a result of this study and which
findings report the same result. Network via an injected `post` (testable offline). Network
failure raises FidelityUnreachable (fail-open); an unparseable body returns None.
"""
from __future__ import annotations

import json
from collections.abc import Callable

from living_evidence.agent.model_call import as_access, send_chat
from living_evidence.agent.openrouter_judge import _default_post, _strip_fences
from living_evidence.tools.fidelity.judge import FidelityUnreachable
from living_evidence.tools.fidelity.results import number_text
from living_evidence.tools.model_servers import ModelAccess

_SYSTEM = """You compare numbers printed in a study's title and abstract with the findings extracted from its full text, for a living evidence synthesis. You get the title, the abstract, numbered NUMBERS from them, each with the sentence it stands in, and the FINDINGS. Use the study's own population, interventions and outcomes; do not assume a disease area or treatment.

For each number say what it is ("is"):
- "result": an estimate this study reports for an effect, an association or a difference between groups.
- "one_group": the rate, share, mean or count of one group alone.
- "other": not a result of this study, such as a number from earlier literature, an assumption, a threshold or a description of the sample.

For a "result" give in "claim_ids" the ids of the findings that report the same result: the same groups compared, the same outcome, and the same population, time window and analysis where the abstract names them. What counts is what the number is about. A finding with an equal number about another outcome or comparison is not the same result. A finding about the same result belongs in the list even when its value differs. Use only ids from the list, and give an empty list when no finding reports this result. For "one_group" and "other" the list is empty.

In "note" say in one plain sentence which groups and outcome the number is about, and, when no finding reports it, that none does.

Respond with ONLY a JSON object: {"numbers": [{"n": int, "is": "result"|"one_group"|"other", "claim_ids": [str], "note": str}]}"""


def _claims_brief(claims: list[dict]) -> str:
    lines = []
    for c in claims:
        ci = c.get("ci")
        ci_s = f" CI {ci}" if ci else ""
        details = "".join(f" {name}={c[key]}" for name, key in (
            ("time", "time_frame"), ("analysis", "analysis"), ("in", "analysis_population"))
            if c.get(key))
        lines.append(
            f"- {c.get('claim_id')}: P={c.get('population')} I={c.get('intervention')} "
            f"C={c.get('comparator')} O={c.get('outcome')} | "
            f"{c.get('effect')}={c.get('value')}{ci_s} dir={c.get('direction')}"
            f"{' |' + details if details else ''}")
    return "\n".join(lines) or "(no findings)"


def _prompt(title: str, abstract: str, numbers: list[dict], claims: list[dict]) -> str:
    listed = "\n".join(f"{n['n']}. {number_text(n)}\n   Sentence: {n['text']}" for n in numbers)
    return (f"TITLE: {title}\n\nABSTRACT: {abstract}\n\nNUMBERS:\n{listed}\n\n"
            f"FINDINGS:\n{_claims_brief(claims)}\n\nReturn the JSON object.")


def prompt_chars(title: str, abstract: str, numbers: list[dict], claims: list[dict]) -> int:
    """How much one study's question sends, for the estimate."""
    return len(_SYSTEM) + len(_prompt(title, abstract, numbers, claims))


class OpenRouterFidelityJudge:
    def __init__(self, api_key: str | ModelAccess, model: str,
                 post: Callable[[str, dict, bytes], bytes] = _default_post):
        self._access = as_access(api_key)
        self._model = model
        self._post = post

    def _ask(self, system: str, user: str) -> dict | None:
        """The reply's JSON object, None when it is unusable. Raises
        FidelityUnreachable when the network fails."""
        payload = {
            "model": self._model,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "temperature": 0,
        }
        try:
            raw = send_chat(self._post, self._access, payload)
        except (OSError, ValueError) as exc:
            raise FidelityUnreachable(f"network error: {exc}") from exc
        try:
            out = json.loads(_strip_fences(json.loads(raw)["choices"][0]["message"]["content"]))
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            return None
        return out if isinstance(out, dict) else None

    def settle(self, title: str, abstract: str, numbers: list[dict], claims: list[dict]) -> list[dict] | None:
        out = self._ask(_SYSTEM, _prompt(title, abstract, numbers, claims))
        if out is None or not isinstance(out.get("numbers"), list):
            return None
        return [entry for entry in out["numbers"] if isinstance(entry, dict)]
