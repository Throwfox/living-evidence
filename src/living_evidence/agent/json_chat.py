"""A small JSON chat client for the label and coding steps.

Ported from the standard-vocabulary pilot's client. One call asks one model
one question and expects one JSON object back:

- the first JSON object in the reply is used, and any text around it ignored;
- transport errors, unparseable replies and replies cut off for length are
  retried a bounded number of times (a cut-off reply with twice the room);
- answers are cached on disk by model, prompt version and messages, so a
  rerun never pays twice for the same question; failures are never cached;
- requests go through the metered transport, so a cost cap applies.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from living_evidence.agent.model_call import as_access, send_chat
from living_evidence.agent.openrouter_judge import _default_post
from living_evidence.tools.model_servers import ModelAccess


@dataclass(frozen=True)
class ChatAnswer:
    ok: bool
    json: dict[str, Any] | None = None
    cached: bool = False
    error: str | None = None
    usage: dict[str, Any] | None = None


def first_json_object(text: str) -> dict[str, Any]:
    """The first JSON object in a model reply. Raises ValueError if there is none."""
    start = (text or "").find("{")
    if start < 0:
        raise ValueError("no JSON object in the reply")
    obj, _ = json.JSONDecoder().raw_decode(text[start:])
    if not isinstance(obj, dict):
        raise ValueError("the reply's JSON is not an object")
    return obj


class JsonChat:
    def __init__(self, api_key: str | ModelAccess, *,
                 post: Callable[[str, dict, bytes], bytes] = _default_post,
                 cache_path: str | Path | None = None,
                 sleep: Callable[[float], None] = time.sleep,
                 max_attempts: int = 3):
        self._access = as_access(api_key)
        self._post = post
        self._sleep = sleep
        self._max_attempts = max(1, int(max_attempts))
        self._cache_path = Path(cache_path) if cache_path else None
        self._cache: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._asking: dict[str, threading.Lock] = {}
        self.calls = 0     # requests actually sent
        if self._cache_path and self._cache_path.exists():
            for line in self._cache_path.read_text(encoding="utf-8").splitlines():
                try:
                    record = json.loads(line)
                    self._cache[record["key"]] = record["json"]
                except (ValueError, KeyError, TypeError):
                    continue

    @staticmethod
    def _key(model: str, prompt_version: str, messages: list[dict[str, str]]) -> str:
        blob = json.dumps([model, prompt_version, messages], ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def is_cached(self, model: str, system: str, user: str, prompt_version: str) -> bool:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        return self._key(model, prompt_version, messages) in self._cache

    def ask(self, model: str, system: str, user: str, prompt_version: str,
            max_tokens: int = 400) -> ChatAnswer:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        key = self._key(model, prompt_version, messages)
        with self._lock:
            if key in self._cache:
                return ChatAnswer(ok=True, json=self._cache[key], cached=True)
            asking = self._asking.setdefault(key, threading.Lock())
        # Another worker may be asking the same: wait for its answer, do not pay twice.
        with asking:
            with self._lock:
                if key in self._cache:
                    return ChatAnswer(ok=True, json=self._cache[key], cached=True)
            return self._send(key, model, messages, prompt_version, max_tokens)

    def _send(self, key: str, model: str, messages: list[dict[str, str]], prompt_version: str,
              max_tokens: int) -> ChatAnswer:
        payload = {"model": model, "messages": messages, "temperature": 0,
                   "max_tokens": int(max_tokens), "usage": {"include": True},
                   "reasoning": {"effort": "low"}}
        error = "no attempt made"
        for attempt in range(1, self._max_attempts + 1):
            try:
                with self._lock:
                    self.calls += 1
                raw = send_chat(self._post, self._access, payload, sleep=self._sleep)
                data = json.loads(raw)
                choice = data["choices"][0]
                if choice.get("finish_reason") == "length":
                    # The answer ran out of room: ask again with twice as much.
                    payload["max_tokens"] = int(payload["max_tokens"]) * 2
                    raise ValueError("the reply was cut off for length")
                content = choice["message"].get("content")
                if not isinstance(content, str):
                    raise ValueError("the reply has no text")
                answer = first_json_object(content)
            except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
                detail = str(exc) or type(exc).__name__
                error = detail if "JSON" in detail else f"{detail} (no usable JSON object)"
                if attempt < self._max_attempts:
                    self._sleep(min(2 ** (attempt - 1), 8))
                continue
            usage = data.get("usage") if isinstance(data, dict) else None
            with self._lock:
                self._cache[key] = answer
                if self._cache_path:
                    self._cache_path.parent.mkdir(parents=True, exist_ok=True)
                    with self._cache_path.open("a", encoding="utf-8") as handle:
                        handle.write(json.dumps({"key": key, "model": model,
                                                 "prompt_version": prompt_version,
                                                 "json": answer}, ensure_ascii=False) + "\n")
            return ChatAnswer(ok=True, json=answer, usage=usage if isinstance(usage, dict) else None)
        return ChatAnswer(ok=False, error=error)
