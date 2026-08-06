"""complete_json must tolerate markdown code fences -- several models wrap
JSON responses in ```json ... ``` even when told to return only JSON (this
was caught live: a real protocol-narrow call returned a fenced response that
json.loads rejected outright, silently degrading to the fail-open path)."""
import json

import pytest

from lit_search import openrouter


def test_strip_fences_removes_json_labeled_fence():
    assert openrouter._strip_fences('```json\n{"a": 1}\n```') == '{"a": 1}'


def test_strip_fences_removes_bare_fence():
    assert openrouter._strip_fences('```\n{"a": 1}\n```') == '{"a": 1}'


def test_strip_fences_leaves_unfenced_text_untouched():
    assert openrouter._strip_fences('{"a": 1}') == '{"a": 1}'


def test_complete_json_parses_fenced_response(monkeypatch):
    monkeypatch.setattr(openrouter, "complete", lambda *a, **k: '```json\n{"a": 1}\n```')
    assert openrouter.complete_json("prompt", "key", "model") == {"a": 1}


def test_complete_json_still_raises_on_genuinely_invalid_json(monkeypatch):
    monkeypatch.setattr(openrouter, "complete", lambda *a, **k: "not json at all")
    with pytest.raises(openrouter.OpenRouterError):
        openrouter.complete_json("prompt", "key", "model")
