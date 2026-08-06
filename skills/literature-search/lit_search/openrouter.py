"""OpenRouter chat-completion helper for standalone-mode LLM calls.

Importable equivalent of scripts/_openrouter_call.py (which stays a
subprocess-only CLI, unmodified, for existing Bash-tool invocations) - this
module exists so lit_search.screen can call OpenRouter in-process with an
injectable callable for testing.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request


class OpenRouterError(RuntimeError):
    pass


def complete(prompt: str, api_key: str, model: str, *, timeout: int = 120) -> str:
    """Call OpenRouter's chat-completions endpoint; return the raw text response."""
    payload = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
    }).encode("utf-8")

    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/chat/completions",
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "literature-search-skill",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        raise OpenRouterError(f"HTTP {e.code}: {e.read().decode('utf-8', errors='replace')}") from e
    except urllib.error.URLError as e:
        raise OpenRouterError(f"Request failed: {e.reason}") from e

    try:
        data = json.loads(body)
        return data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, json.JSONDecodeError) as e:
        raise OpenRouterError(f"Failed to parse response: {e}\nBody: {body}") from e


def _strip_fences(text: str) -> str:
    """Some models wrap JSON in ```json ... ``` even when told to return only
    JSON - strip that before parsing rather than treating it as invalid."""
    t = text.strip()
    if t.startswith("```"):
        t = t[3:]
        if t.startswith("json"):
            t = t[4:]
        if t.endswith("```"):
            t = t[:-3]
    return t.strip()


def complete_json(prompt: str, api_key: str, model: str, *, timeout: int = 120) -> dict:
    """Call OpenRouter and parse the response content as JSON."""
    text = complete(prompt, api_key, model, timeout=timeout)
    try:
        return json.loads(_strip_fences(text))
    except json.JSONDecodeError as e:
        raise OpenRouterError(f"Model response was not valid JSON: {e}\nResponse: {text}") from e
