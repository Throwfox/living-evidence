"""OpenRouter-backed field normalizer (agent/ layer).

One bounded LLM call: a verbatim facet label + the dimension's vocab -> the best
canonical code, a confidence, and (when nothing fits) a proposed new provisional
entry. Network via an injected `post` (testable offline). Any failure raises
NormalizerUnreachable so the pipeline fails OPEN (leaves the field uncoded).
"""
from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from living_evidence.agent.openrouter_judge import _default_post, _strip_fences
from living_evidence.tools.normalize.normalizer import NormalizerUnreachable
from living_evidence.tools.normalize.prompting import (
    PROMPT_VERSION, SYSTEM_PROMPT, user_prompt,
)
from living_evidence.tools.normalize.vocab import Vocab

_ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"


def _json_object(text: str) -> dict[str, Any]:
    """Parse one model JSON object, tolerating fences and surrounding text.

    OpenRouter providers occasionally return the requested object followed by a
    brief explanation.  ``json.loads`` rejects that otherwise-valid response as
    ``Extra data``.  Decode the first complete object in that case while still
    rejecting responses that contain no JSON object or whose first JSON value is
    not an object.
    """
    cleaned = _strip_fences(text)
    try:
        value = json.loads(cleaned)
    except json.JSONDecodeError as first_error:
        start = cleaned.find("{")
        if start < 0:
            raise first_error
        value, _end = json.JSONDecoder().raw_decode(cleaned[start:])
    if not isinstance(value, dict):
        raise TypeError("normalizer response is not a JSON object")
    return value

class OpenRouterFieldNormalizer:
    prompt_version = PROMPT_VERSION

    def __init__(self, api_key: str, model: str,
                 post: Callable[[str, dict, bytes], bytes] = _default_post):
        self._api_key = api_key
        self._model = model
        self._post = post

    def normalize(self, label: str, dimension: str, vocab: Vocab) -> dict[str, Any]:
        user = user_prompt(label, dimension, vocab)
        payload = json.dumps({
            "model": self._model,
            "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                         {"role": "user", "content": user}],
            "temperature": 0,
        }).encode()
        headers = {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}
        try:
            raw = self._post(_ENDPOINT, headers, payload)
        except (OSError, ValueError) as exc:
            raise NormalizerUnreachable(f"network error: {exc}") from exc
        try:
            data = json.loads(raw)
            content = data["choices"][0]["message"]["content"]
            if not isinstance(content, str):
                raise TypeError("normalizer response content is not text")
            out = _json_object(content)
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
            raise NormalizerUnreachable(f"unparseable normalizer response: {exc}") from exc
        return {"code": out.get("code"), "confidence": out.get("confidence"),
                "proposed_new": out.get("proposed_new")}
