"""Minimal OpenRouter client for the normalizer pilot.

- Reads the key from living-evidence-main/config.json; never prints or logs it.
- Lenient JSON parsing: takes the FIRST JSON object in the reply and ignores
  any text after it (the "Extra data" failure seen in the 11/09 trial).
- Bounded retries on transport errors, 429/5xx and unparseable replies.
- On-disk cache (JSONL) keyed by model + prompt version + messages, so a rerun
  never pays twice for the same call.
- Records token usage and cost reported by OpenRouter.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_CONFIG = Path.home() / "Desktop/Living Evidence/living-evidence-main/config.json"


def first_json_object(text: str):
    t = (text or "").strip()
    if t.startswith("```"):
        t = t.strip("`")
        t = t[t.find("\n") + 1:] if "\n" in t else t
    i = t.find("{")
    if i < 0:
        raise ValueError("no JSON object in reply")
    obj, _ = json.JSONDecoder().raw_decode(t[i:])
    if not isinstance(obj, dict):
        raise ValueError("reply JSON is not an object")
    return obj


class Client:
    def __init__(self, cache_path: str | Path, config_path: str | Path = DEFAULT_CONFIG, timeout: int = 90):
        self._key = json.loads(Path(config_path).read_text(encoding="utf-8")).get("openrouter_api_key") or ""
        if not self._key:
            raise SystemExit("openrouter_api_key is empty in config.json")
        self._timeout = timeout
        self._cache_path = Path(cache_path)
        self._cache_path.parent.mkdir(parents=True, exist_ok=True)
        self._cache = {}
        if self._cache_path.exists():
            for line in self._cache_path.read_text(encoding="utf-8").splitlines():
                try:
                    rec = json.loads(line)
                    self._cache[rec["key"]] = rec
                except (ValueError, KeyError):
                    continue
        self._lock = threading.Lock()
        self.spent = 0.0
        self.calls = 0

    @staticmethod
    def _key_for(model, prompt_version, messages):
        blob = json.dumps([model, prompt_version, messages], ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(blob.encode()).hexdigest()

    def _post(self, payload: dict) -> dict:
        req = urllib.request.Request(
            ENDPOINT, data=json.dumps(payload).encode(),
            headers={"Authorization": f"Bearer {self._key}", "Content-Type": "application/json",
                     "X-Title": "living-evidence normalizer pilot"})
        with urllib.request.urlopen(req, timeout=self._timeout) as resp:
            return json.loads(resp.read())

    def ask_json(self, model: str, system: str, user: str, prompt_version: str,
                 max_tokens: int = 400, attempts: int = 3) -> dict:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        key = self._key_for(model, prompt_version, messages)
        with self._lock:
            if key in self._cache:
                return {**self._cache[key]["result"], "_cached": True}
        payload = {"model": model, "messages": messages, "temperature": 0, "max_tokens": max_tokens,
                   "usage": {"include": True}, "reasoning": {"effort": "low"}}
        last_err = None
        for attempt in range(attempts):
            try:
                data = self._post(payload)
                choice = data["choices"][0]
                if choice.get("finish_reason") == "length":
                    # hidden reasoning used up the output budget: retry with more room
                    payload["max_tokens"] = int(payload["max_tokens"] * 2)
                    raise ValueError("reply truncated (finish_reason=length)")
                text = choice["message"].get("content") or ""
                obj = first_json_object(text)
                cost = float((data.get("usage") or {}).get("cost") or 0.0)
                result = {"ok": True, "json": obj, "cost": cost}
                with self._lock:
                    self.spent += cost
                    self.calls += 1
                    self._cache[key] = {"key": key, "model": model, "prompt_version": prompt_version,
                                        "user": user, "result": result}
                    with self._cache_path.open("a", encoding="utf-8") as fh:
                        fh.write(json.dumps(self._cache[key], ensure_ascii=False) + "\n")
                return result
            except urllib.error.HTTPError as e:
                last_err = f"HTTP {e.code}"
                if e.code not in (408, 429, 500, 502, 503, 504):
                    break
            except (OSError, ValueError, KeyError, IndexError, TypeError) as e:
                last_err = f"{type(e).__name__}: {e}"
            time.sleep(2 * (attempt + 1))
        return {"ok": False, "error": last_err}
