"""OpenRouter-backed PICOS refiner (agent/ layer).

One bounded LLM call that turns a vague PICOS into clarifying questions + concrete
wording suggestions, using the shared PICOS criteria in `agent/prompts/picos.py`
(same rubric as the skill's Phase-0 interview — reused, not re-authored). Network
access is via an injected `post` callable so the refiner is testable offline. Any
failure (network, non-2xx, unparseable) raises `RefineUnreachable` so the caller
fails OPEN (deterministic vagueness flags still returned).
"""
from __future__ import annotations

import json
import urllib.request
from collections.abc import Callable
from functools import partial
from typing import Any

from living_evidence.agent.model_call import as_access, send_chat
from living_evidence.agent.prompts.picos import REFINE_SYSTEM
from living_evidence.tools.intent.refine import RefineUnreachable
from living_evidence.tools.cost.meter import metered_send
from living_evidence.tools.model_servers import ModelAccess

TIMEOUT = 30                                   # seconds; a model server has its own in the settings


def _send(url: str, headers: dict[str, str], body: bytes, timeout: float = TIMEOUT) -> bytes:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
        return resp.read()


def _default_post(url: str, headers: dict[str, str], body: bytes, timeout: float = TIMEOUT) -> bytes:
    # Every real model call goes through the cost meter when one is active:
    # it refuses the call once a cap is reached and records what the call cost.
    return metered_send(partial(_send, timeout=timeout), url, headers, body)


def _strip_fences(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = t[3:]
        if t.startswith("json"):
            t = t[4:]
        if t.endswith("```"):
            t = t[:-3]
    return t.strip()


class OpenRouterIntentRefiner:
    def __init__(self, api_key: str | ModelAccess, model: str,
                 post: Callable[[str, dict, bytes], bytes] = _default_post):
        self._access = as_access(api_key)
        self._model = model
        self._post = post

    def refine_picos(self, picos: dict[str, Any],
                     research_question: str) -> dict[str, Any]:
        user = (
            f"Research question: {research_question or '(none given)'}\n\n"
            f"Current PICOS (JSON):\n{json.dumps(picos or {}, ensure_ascii=False)}\n\n"
            "Sharpen the underspecified components."
        )
        payload = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": REFINE_SYSTEM},
                {"role": "user", "content": user},
            ],
            "temperature": 0,
        }
        try:
            raw = send_chat(self._post, self._access, payload)
        except (OSError, ValueError) as exc:
            raise RefineUnreachable(f"network error: {exc}") from exc
        try:
            data = json.loads(raw)
            content = data["choices"][0]["message"]["content"]
            out = json.loads(_strip_fences(content))
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
            raise RefineUnreachable(f"unparseable refine response: {exc}") from exc
        if not isinstance(out, dict):
            raise RefineUnreachable(f"refine response was not a JSON object: {out!r}")
        return {
            "clarifying_questions": out.get("clarifying_questions", []),
            "suggestions": out.get("suggestions", {}),
        }
