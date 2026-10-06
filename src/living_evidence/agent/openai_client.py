"""OpenAI-backed field normalizer -- one of the swappable multi-LLM-backend
options (config `llm_backend: "openai"`), alongside OpenRouter (the
default, `openrouter_normalizer.py`) and Anthropic (`anthropic_client.py`).
Same call shape as `openrouter_normalizer.py`: a bounded single LLM call,
network via an injected `post` (testable offline), any failure raises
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

_ENDPOINT = "https://api.openai.com/v1/chat/completions"

class OpenAIFieldNormalizer:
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
            out = json.loads(_strip_fences(content))
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
            raise NormalizerUnreachable(f"unparseable normalizer response: {exc}") from exc
        if not isinstance(out, dict):
            raise NormalizerUnreachable("normalizer did not return a JSON object")
        return {"code": out.get("code"), "confidence": out.get("confidence"),
                "proposed_new": out.get("proposed_new")}
