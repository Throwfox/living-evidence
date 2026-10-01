"""lit_search.http - retry/backoff + auth-error mapping (no network)."""
import pytest

from lit_search.http import AuthError, HttpError, get_with_retry


def test_returns_first_success():
    calls = []

    def get(url, params, headers):
        calls.append(1)
        return "ok"

    assert get_with_retry(get, "u", {}, {}, sleep=lambda s: None) == "ok"
    assert len(calls) == 1


def test_retries_429_then_succeeds():
    responses = [HttpError(429), HttpError(503), "ok"]
    slept = []

    def get(url, params, headers):
        r = responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    assert get_with_retry(get, "u", {}, {}, sleep=slept.append, retries=3, backoff=1.0) == "ok"
    assert slept == [1.0, 2.0]


def test_gives_up_after_retries():
    def get(url, params, headers):
        raise HttpError(429)

    with pytest.raises(HttpError):
        get_with_retry(get, "u", {}, {}, sleep=lambda s: None, retries=2)


@pytest.mark.parametrize("status", [401, 403])
def test_auth_failures_raise_auth_error_without_retry(status):
    calls = []

    def get(url, params, headers):
        calls.append(1)
        raise HttpError(status, "nope")

    with pytest.raises(AuthError):
        get_with_retry(get, "u", {}, {}, sleep=lambda s: None)
    assert len(calls) == 1


def test_non_retryable_error_propagates_immediately():
    def get(url, params, headers):
        raise HttpError(400, "bad query")

    with pytest.raises(HttpError) as exc:
        get_with_retry(get, "u", {}, {}, sleep=lambda s: None)
    assert exc.value.status == 400
