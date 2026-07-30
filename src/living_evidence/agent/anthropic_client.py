"""Anthropic-backed field normalizer -- one of the swappable multi-LLM-backend
options (config `llm_backend: "anthropic"`), alongside OpenRouter (the
default, `openrouter_normalizer.py`) and OpenAI (`openai_client.py`).

Anthropic's Messages API has a genuinely different shape from OpenAI-style
chat completions -- `system` is a top-level request field, not a message in
the `messages` list, and the response's text lives in a `content` block list,
not `choices[0].message.content`. This is NOT a copy of openai_client.py.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from living_evidence.agent.openrouter_judge import _default_post, _strip_fences
from living_evidence.tools.normalize.normalizer import NormalizerUnreachable
from living_evidence.tools.normalize.vocab import Vocab

_ENDPOINT = "https://api.anthropic.com/v1/messages"
_API_VERSION = "2023-06-01"

_SYSTEM = (
    "You map a verbatim study field label to a canonical code from a controlled "
    "vocabulary for a living evidence synthesis on GLP-1 receptor agonists and "
    "cancer. Choose the SINGLE best existing code whose concept matches the label. "
    "Distinct concepts get distinct codes — never merge a narrower concept into a "
    "broader one (e.g. MACE is NOT the same as a general grade>=2 cardiac-events "
    "category). If NO existing code fits, set code=null and propose a new entry "
    "{code (kebab-case), label, synonyms[]} as proposed_new; otherwise proposed_new "
    "is null. Respond with ONLY a JSON object: "
    '{"code": <code|null>, "confidence": 0..1, "proposed_new": <obj|null>}.'
)


def _vocab_brief(vocab: Vocab) -> str:
    lines = []
    for e in vocab.entries.values():
        syn = "; ".join(e.synonyms)
        lines.append(f"- {e.code}: {e.label}" + (f" (syn: {syn})" if syn else "")
                     + (f" [def: {e.definition}]" if e.definition else ""))
    return "\n".join(lines) or "(empty vocabulary)"


class AnthropicFieldNormalizer:
    def __init__(self, api_key: str, model: str, max_tokens: int = 1024,
                 post: Callable[[str, dict, bytes], bytes] = _default_post):
        self._api_key = api_key
        self._model = model
        self._max_tokens = max_tokens
        self._post = post

    def normalize(self, label: str, dimension: str, vocab: Vocab) -> dict[str, Any]:
        user = (f"Dimension: {dimension}\n\nControlled vocabulary:\n{_vocab_brief(vocab)}\n\n"
                f"Label to map: {label!r}\n\nReturn the JSON object.")
        payload = json.dumps({
            "model": self._model,
            "max_tokens": self._max_tokens,
            "system": _SYSTEM,
            "messages": [{"role": "user", "content": user}],
        }).encode()
        headers = {"x-api-key": self._api_key, "anthropic-version": _API_VERSION,
                   "Content-Type": "application/json"}
        try:
            raw = self._post(_ENDPOINT, headers, payload)
        except (OSError, ValueError) as exc:
            raise NormalizerUnreachable(f"network error: {exc}") from exc
        try:
            data = json.loads(raw)
            content = data["content"][0]["text"]
            out = json.loads(_strip_fences(content))
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
            raise NormalizerUnreachable(f"unparseable normalizer response: {exc}") from exc
        if not isinstance(out, dict):
            raise NormalizerUnreachable("normalizer did not return a JSON object")
        return {"code": out.get("code"), "confidence": out.get("confidence"),
                "proposed_new": out.get("proposed_new")}
