"""Study context card: one call per paper, read beside every chunk.

Each chunk is extracted on its own. A Results chunk that says "compared with the
control group" cannot tell what the control group received, so labels came out
as "Control group (non-users)" and could not be coded or grouped. The card
summarises, from the paper's own title, abstract and methods, who was compared
with whom; the extractors and the judge read it beside every chunk. Claims are
never extracted from the card.

Pilot (2026-11-18, three papers, extractors only): exact-number recall 40% ->
67%, comparator labels naming no drug 35 of 47 -> 0 of 150.
"""
from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from typing import Any

from living_evidence.agent.model_call import as_access, send_chat
from living_evidence.agent.openrouter_judge import _default_post, _strip_fences
from living_evidence.tools.extract.extractor import ExtractorUnreachable
from living_evidence.tools.model_servers import ModelAccess

CONTEXT_PROMPT_VERSION = "study-context-v1"
_MAX_RAW_CHARS = 2000

CONTEXT_SYSTEM = (
    "You read the title, abstract and methods of one study and summarise who was "
    "compared with whom, so that results reported later in shorthand (\"the control "
    "group\", \"non-users\", \"cohort 2\") can be understood. Copy the paper's own "
    "definitions; do not infer, and do not report results. If a group is defined by "
    "not receiving a drug or procedure, say which drug, class or procedure. Use null "
    "when the text does not say.\n"
    "Return only JSON:\n"
    '{"population": "<who was studied: the defining disease or condition and key '
    'inclusion criteria, one sentence>",\n'
    ' "exposure_groups": [{"name": "<as the paper calls the group>", "definition": '
    '"<drug(s), class or procedure, and how exposure was defined>"}],\n'
    ' "comparator_groups": [{"name": "<as the paper calls the group>", "definition": '
    '"<what the group received or did not receive>"}],\n'
    ' "outcomes": [{"name": "...", "definition": "<definition; for a composite, its '
    'components>", "primary": true|false}],\n'
    ' "design": "<e.g. retrospective cohort, 1:1 propensity score matching, '
    'active-comparator new-user design, randomised trial>",\n'
    ' "data_source": "...", "follow_up": "...", "subgroups": ["..."]}'
)


def _json_object(text: str) -> dict[str, Any]:
    cleaned = _strip_fences(text).strip()
    try:
        value = json.loads(cleaned)
    except json.JSONDecodeError as first_error:
        start = cleaned.find("{")
        if start < 0:
            raise first_error
        value, _end = json.JSONDecoder().raw_decode(cleaned[start:])
    if not isinstance(value, dict):
        raise TypeError(f"expected a JSON object, got {type(value).__name__}")
    return value


def card_text(card: dict[str, Any] | None) -> str | None:
    """The card as the extractors and the judge read it (stable JSON)."""
    if not card:
        return None
    return json.dumps(card, ensure_ascii=False, sort_keys=True, indent=1)


class OpenRouterStudyContext:
    """Writes the study context card with one model call (`post` is injected)."""

    def __init__(self, api_key: str | ModelAccess, model: str,
                 post: Callable[[str, dict, bytes], bytes] = _default_post,
                 *, max_attempts: int = 1,
                 sleep: Callable[[float], None] = time.sleep):
        self._access = as_access(api_key)
        self.model = model
        self._backend = self._access.backend(model)
        self._post = post
        self._max_attempts = max(1, int(max_attempts))
        self._sleep = sleep
        self.last_failure_trace: dict[str, Any] | None = None

    def recipe(self) -> dict[str, Any]:
        return {"model": self.model, "prompt_version": CONTEXT_PROMPT_VERSION,
                "system": CONTEXT_SYSTEM}

    def signature(self, source_text: str, title: str | None) -> str:
        """Identifies one card: recipe plus the exact text it was written from."""
        payload = {**self.recipe(), "title": title,
                   "source_sha256": hashlib.sha256(source_text.encode("utf-8")).hexdigest()}
        return hashlib.sha256(json.dumps(
            payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def write(self, source_text: str, title: str | None
              ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Return (card, trace). Raises ExtractorUnreachable when no usable card
        comes back after the allowed attempts."""
        user = (f"Title: {title or '(no title)'}\n\n"
                f"Title, abstract and methods:\n{source_text or '(no text)'}")
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": CONTEXT_SYSTEM},
                         {"role": "user", "content": user}],
            "temperature": 0,
        }
        history: list[dict[str, Any]] = []
        last_error = "unknown error"
        for attempt in range(1, self._max_attempts + 1):
            started = time.perf_counter()
            raw: bytes | None = None
            try:
                raw = send_chat(self._post, self._access, payload, sleep=self._sleep)
                data = json.loads(raw)
                content = data["choices"][0]["message"]["content"]
                if not isinstance(content, str):
                    raise TypeError("study context response content is not text")
                card = _json_object(content)
            except Exception as exc:  # noqa: BLE001 - any failure is a failed attempt
                last_error = f"{type(exc).__name__}: {str(exc)[:300]}"
                history.append({
                    "attempt": attempt, "outcome": "error", "error": last_error,
                    "raw_response": (raw.decode("utf-8", "replace")[:_MAX_RAW_CHARS]
                                     if raw else None),
                    "latency_ms": round((time.perf_counter() - started) * 1000, 3),
                })
            else:
                latency = round((time.perf_counter() - started) * 1000, 3)
                history.append({"attempt": attempt, "outcome": "success", "error": None,
                                "latency_ms": latency})
                usage = data.get("usage") if isinstance(data, dict) else None
                return card, {
                    "role": "study_context", "backend": self._backend, "model": self.model,
                    "prompt_version": CONTEXT_PROMPT_VERSION, "attempt": attempt,
                    "latency_ms": sum(x["latency_ms"] for x in history),
                    "error": None, "output": card, "usage": usage,
                    "source_characters": len(source_text or ""),
                    "attempt_history": history,
                }
            if attempt < self._max_attempts:
                self._sleep(min(2 ** (attempt - 1), 4))
        self.last_failure_trace = {
            "role": "study_context", "backend": self._backend, "model": self.model,
            "prompt_version": CONTEXT_PROMPT_VERSION, "attempt": self._max_attempts,
            "latency_ms": sum(x["latency_ms"] for x in history),
            "error": last_error, "output": None, "attempt_history": history,
        }
        raise ExtractorUnreachable(f"study context card failed: {last_error}")
