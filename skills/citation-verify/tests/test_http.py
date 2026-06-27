import httpx
import pytest
import respx
import citation_verify.http as http_mod
from citation_verify.http import fetch_with_retry, HttpFailure, _client_instance


@respx.mock
async def test_returns_200():
    respx.get("https://example.com/x").mock(return_value=httpx.Response(200, text="ok"))
    resp = await fetch_with_retry("GET", "https://example.com/x", source="test")
    assert resp.text == "ok"


@respx.mock
async def test_retries_5xx():
    route = respx.get("https://example.com/x").mock(side_effect=[
        httpx.Response(500),
        httpx.Response(503),
        httpx.Response(200, text="finally"),
    ])
    resp = await fetch_with_retry("GET", "https://example.com/x", source="test", base_backoff=0.01)
    assert resp.text == "finally"
    assert route.call_count == 3


@respx.mock
async def test_4xx_returns_immediately():
    route = respx.get("https://example.com/x").mock(return_value=httpx.Response(404))
    with pytest.raises(HttpFailure):
        await fetch_with_retry("GET", "https://example.com/x", source="test", base_backoff=0.01)
    assert route.call_count == 1


@respx.mock
async def test_429_honors_retry_after():
    route = respx.get("https://example.com/x").mock(side_effect=[
        httpx.Response(429, headers={"Retry-After": "0"}),
        httpx.Response(200, text="ok"),
    ])
    resp = await fetch_with_retry("GET", "https://example.com/x", source="test", base_backoff=0.01)
    assert resp.status_code == 200
    assert route.call_count == 2


@respx.mock
async def test_5xx_exhausted_raises():
    respx.get("https://example.com/x").mock(return_value=httpx.Response(500))
    with pytest.raises(HttpFailure):
        await fetch_with_retry(
            "GET", "https://example.com/x", source="test", max_retries=2, base_backoff=0.01
        )


@respx.mock
async def test_client_rebuilds_on_new_event_loop():
    """Codex Q3 hotfix: AsyncClient must rebuild when event loop changes."""
    respx.get("https://example.com/x").mock(return_value=httpx.Response(200, text="ok"))
    resp = await fetch_with_retry("GET", "https://example.com/x", source="test")
    first_client = _client_instance()
    assert resp.text == "ok"

    # Simulate a new event loop becoming current by forcing a loop_id mismatch.
    http_mod._client_loop_id = -1  # force mismatch
    new_client = _client_instance()
    assert new_client is not first_client, "client should rebuild when loop changes"
