"""The small JSON chat client used by the label and coding steps."""
import json

import pytest

from living_evidence.agent import openrouter_judge
from living_evidence.agent.json_chat import JsonChat
from living_evidence.tools.cost.meter import BudgetExceeded


def _reply(obj=None, *, text=None, finish="stop"):
    content = text if text is not None else json.dumps(obj)
    return json.dumps({
        "choices": [{"message": {"content": content}, "finish_reason": finish}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "cost": 0.001},
    }).encode()


class _Post:
    """Scripted transport: returns the queued replies in order and records requests."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.bodies = []

    def __call__(self, url, headers, body):
        self.bodies.append(json.loads(body))
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return reply


def _chat(post, **kwargs):
    return JsonChat("k", post=post, sleep=lambda _s: None, **kwargs)


def test_answer_is_parsed_and_counted():
    post = _Post(_reply({"analysis_type": "main"}))
    chat = _chat(post)
    answer = chat.ask("m/one", "system", "user", "v1")
    assert answer.ok and answer.json == {"analysis_type": "main"} and not answer.cached
    assert chat.calls == 1
    assert post.bodies[0]["model"] == "m/one" and post.bodies[0]["temperature"] == 0


@pytest.mark.parametrize("text", [
    '{"a": 1}\nThat is my answer.', 'Here it is: {"a": 1} and more', '```json\n{"a": 1}\n```',
])
def test_first_json_object_in_the_reply_is_used(text):
    assert _chat(_Post(_reply(text=text))).ask("m", "s", "u", "v1").json == {"a": 1}


def test_a_cached_answer_sends_nothing(tmp_path):
    cache = tmp_path / "cache.jsonl"
    first = _chat(_Post(_reply({"a": 1})), cache_path=cache)
    first.ask("m", "s", "u", "v1")

    post = _Post()                                   # would raise IndexError if called
    again = _chat(post, cache_path=cache)
    answer = again.ask("m", "s", "u", "v1")

    assert answer.ok and answer.cached and answer.json == {"a": 1}
    assert again.calls == 0 and post.bodies == []


def test_a_different_model_prompt_version_or_message_is_not_a_cache_hit(tmp_path):
    cache = tmp_path / "cache.jsonl"
    _chat(_Post(_reply({"a": 1})), cache_path=cache).ask("m", "s", "u", "v1")
    post = _Post(_reply({"a": 2}), _reply({"a": 3}), _reply({"a": 4}))
    chat = _chat(post, cache_path=cache)
    assert chat.ask("other", "s", "u", "v1").json == {"a": 2}
    assert chat.ask("m", "s", "u", "v2").json == {"a": 3}
    assert chat.ask("m", "s", "different", "v1").json == {"a": 4}


def test_a_truncated_reply_is_retried_with_twice_the_room():
    post = _Post(_reply(text='{"a": ', finish="length"), _reply({"a": 1}))
    chat = _chat(post)
    answer = chat.ask("m", "s", "u", "v1", max_tokens=300)
    assert answer.ok and answer.json == {"a": 1} and chat.calls == 2
    assert [b["max_tokens"] for b in post.bodies] == [300, 600]


def test_an_unparseable_reply_fails_after_a_bounded_number_of_attempts(tmp_path):
    cache = tmp_path / "cache.jsonl"
    post = _Post(*[_reply(text="no json here")] * 3)
    chat = _chat(post, cache_path=cache, max_attempts=3)
    answer = chat.ask("m", "s", "u", "v1")
    assert not answer.ok and answer.json is None and "JSON" in answer.error
    assert chat.calls == 3
    # A failure is never cached: the next run must be able to try again.
    assert not cache.exists() or cache.read_text() == ""


def test_a_transport_error_is_retried():
    post = _Post(OSError("connection reset"), _reply({"a": 1}))
    assert _chat(post).ask("m", "s", "u", "v1").json == {"a": 1}


def test_a_reply_that_is_not_an_object_is_a_failure():
    post = _Post(*[_reply(text="[1, 2, 3]")] * 2)
    assert not _chat(post, max_attempts=2).ask("m", "s", "u", "v1").ok


def test_a_cost_stop_is_not_swallowed_as_a_failed_call():
    post = _Post(BudgetExceeded(1.0, 1.0))
    with pytest.raises(BudgetExceeded):
        _chat(post).ask("m", "s", "u", "v1")


def test_the_default_transport_is_the_metered_one():
    assert JsonChat("k")._post is openrouter_judge._default_post
