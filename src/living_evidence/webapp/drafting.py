"""OpenRouter-backed drafting for the protocol wizard's AI-assist steps.

Two one-off LLM calls, modeled on agent/openrouter_normalizer.py's call shape:
draft a PubMed search query from PICO, and draft inclusion/exclusion criteria
+ scope_string from PICO -- reproducing the rules in
skills/living-evidence/SKILL.md's PICOS section so the web wizard behaves like
the conversational skill it replaces. Network via an injected `post`
(testable offline); any failure raises DraftingUnreachable so callers can
fall back to a deterministic default instead of crashing the wizard.
"""
from __future__ import annotations

import json
from collections.abc import Callable

from living_evidence.agent.openrouter_judge import _default_post, _strip_fences

_ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"

_QUERY_SYSTEM = (
    "You turn a research question and PICOS into a single PubMed advanced "
    "search query string (MeSH terms plus free-text synonyms joined with "
    'AND/OR, e.g. \'("GLP-1 Receptor Agonists"[Mesh] OR semaglutide OR '
    "liraglutide) AND (cancer OR neoplasm)'). Respond with ONLY a JSON object: "
    '{"query": "<the search query string>"}.'
)

_CRITERIA_SYSTEM = (
    "You help set up a literature-screening protocol for a living evidence "
    "synthesis. Given a research question and confirmed PICOS, turn the PICOS "
    "into a few numbered, checkable inclusion and exclusion rules (e.g. "
    "inclusion: 'human study of the intervention reporting the outcome in the "
    "target population'; exclusion: 'non-matching intervention', "
    "'non-human/preclinical only'). Then author a rich, multi-criterion "
    "scope_string paragraph from the confirmed PICOS + criteria -- this is "
    "what a relevance judge will screen papers against, so make the "
    "population and outcome boundaries explicit (spell out a Union boundary "
    "rather than silently picking one side of it). Respond with ONLY a JSON "
    'object: {"inclusion": ["..."], "exclusion": ["..."], "scope_string": "..."}.'
)


class DraftingUnreachable(RuntimeError):
    """Raised when the drafting LLM call fails or returns unusable output."""


class OpenRouterProtocolDrafter:
    def __init__(self, api_key: str, model: str,
                 post: Callable[[str, dict, bytes], bytes] = _default_post):
        self._api_key = api_key
        self._model = model
        self._post = post

    def _call(self, system: str, user: str) -> dict:
        payload = json.dumps({
            "model": self._model,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "temperature": 0,
        }).encode()
        headers = {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}
        try:
            raw = self._post(_ENDPOINT, headers, payload)
        except (OSError, ValueError) as exc:
            raise DraftingUnreachable(f"network error: {exc}") from exc
        try:
            data = json.loads(raw)
            content = data["choices"][0]["message"]["content"]
            out = json.loads(_strip_fences(content))
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
            raise DraftingUnreachable(f"unparseable drafting response: {exc}") from exc
        if not isinstance(out, dict):
            raise DraftingUnreachable("drafter did not return a JSON object")
        return out

    @staticmethod
    def _picos_brief(research_question: str, picos: dict) -> str:
        lines = [f"- {k}: {v}" for k, v in picos.items() if v]
        return f"Research question: {research_question}\n\nPICOS:\n" + "\n".join(lines)

    def draft_query(self, research_question: str, picos: dict) -> str:
        out = self._call(_QUERY_SYSTEM,
                         self._picos_brief(research_question, picos) + "\n\nReturn the JSON object.")
        query = out.get("query")
        if not query:
            raise DraftingUnreachable("drafter returned no query")
        return str(query)

    def draft_criteria(self, research_question: str, picos: dict) -> dict:
        out = self._call(_CRITERIA_SYSTEM,
                         self._picos_brief(research_question, picos) + "\n\nReturn the JSON object.")
        return {
            "inclusion": [str(x) for x in (out.get("inclusion") or [])],
            "exclusion": [str(x) for x in (out.get("exclusion") or [])],
            "scope_string": str(out.get("scope_string") or ""),
        }


def fallback_query(research_question: str, picos: dict) -> str:
    """Deterministic query when no openrouter_api_key is configured."""
    terms = [v for v in (picos.get("intervention"), picos.get("outcome")) if v]
    return " AND ".join(terms) if terms else research_question


def fallback_criteria(research_question: str, picos: dict) -> dict:
    """Deterministic inclusion/exclusion when no openrouter_api_key is configured."""
    pop = picos.get("population") or "the target population"
    interv = picos.get("intervention") or "the intervention of interest"
    outcome = picos.get("outcome") or "the outcome of interest"
    return {
        "inclusion": [f"Human study of {interv} reporting {outcome} in {pop}"],
        "exclusion": ["Non-human or preclinical-only studies",
                      f"Studies that do not involve {interv}"],
        "scope_string": (f"{research_question} Population: {pop}. Intervention: {interv}. "
                         f"Outcome: {outcome}."),
    }
