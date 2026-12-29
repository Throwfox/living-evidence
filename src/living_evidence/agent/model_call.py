"""Sending one chat request to the server its model is on.

OpenRouter gets the request exactly as the client built it, once: each client has its own
retries. Another server (`model_servers` in config.json) gets it without the fields only
OpenRouter knows, and two answers are handled here for every client alike:

- 400 to a request with a `response_format`: asked again once without it. The clients read
  the JSON out of the reply's text either way.
- 429 (too many requests) and 5xx: asked again after longer and longer waits.

Every server, OpenRouter too, has one queue for the whole program: no more calls at the
same time than its `max_parallel`, whoever sends them, and when it answers 429 or names a
time in Retry-After, nobody sends it anything until that time has passed.
"""
from __future__ import annotations

import inspect
import json
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from functools import partial
from typing import Any
from urllib.error import HTTPError

from living_evidence.tools.cost.meter import active_meter
from living_evidence.tools.model_servers import ModelAccess, Route

Post = Callable[[str, dict, bytes], bytes]
WAITS = (2, 4, 8, 16, 30)                      # seconds; together a minute, so a limit per minute passes
LONGEST_WAIT = 60                              # whatever the server's Retry-After says


def as_access(key_or_access: str | ModelAccess) -> ModelAccess:
    """A plain key means OpenRouter for every model."""
    return key_or_access if isinstance(key_or_access, ModelAccess) else ModelAccess(key_or_access)


def _asked_to_wait(error: HTTPError) -> float:
    try:
        return max(0.0, float((error.headers or {}).get("Retry-After") or 0))
    except (TypeError, ValueError):            # a date, or nothing usable
        return 0.0


def _wait(planned: float, error: HTTPError) -> float:
    return min(max(planned, _asked_to_wait(error)), LONGEST_WAIT)


_real_sleep = time.sleep


def _rest(seconds: float, sleep: Callable[[float], None] | None) -> None:
    """Wait, but not on after the run was cancelled."""
    sleep, meter = sleep or time.sleep, active_meter()
    if meter is not None and sleep is _real_sleep:
        meter.rest(seconds)
    else:
        sleep(seconds)


class _Queue:
    """The calls to one server: how many are there now, and until when it wants none."""

    def __init__(self) -> None:
        self._turn = threading.Condition()
        self._there = 0
        self._pauses: dict[int | None, float] = {}       # who waits by itself, or None -> until

    def _paused_until(self) -> float:
        now, me = time.monotonic(), threading.get_ident()
        self._pauses = {who: until for who, until in self._pauses.items() if until > now}
        return max((until for who, until in self._pauses.items() if who != me), default=0.0)

    def pause(self, seconds: float, *, waits_itself: bool) -> None:
        """Hold every call back this long. The worker that got the refusal is left out when
        it waits before it asks again anyway."""
        who = threading.get_ident() if waits_itself else None
        with self._turn:
            self._pauses[who] = max(self._pauses.get(who, 0.0), time.monotonic() + seconds)

    @contextmanager
    def place(self, at_once: int, sleep: Callable[[float], None] | None) -> Iterator[None]:
        rested = 0.0                           # the pause this call has already waited for
        while True:
            with self._turn:
                until = self._paused_until()
                if until <= rested:
                    if self._there < at_once:
                        self._there += 1
                        break
                    self._turn.wait(0.2)
                    until = 0.0
            if until:
                _rest(max(0.0, until - time.monotonic()), sleep)
                rested = until
            elif (meter := active_meter()) is not None:
                meter.check()                  # cancelled while it waited
        try:
            yield
        finally:
            with self._turn:
                self._there -= 1
                self._turn.notify()


_queues: dict[str, _Queue] = {}
_queues_lock = threading.Lock()


def _send(post: Post, route: Route, body: Mapping[str, Any], pause: float,
          sleep: Callable[[float], None] | None) -> bytes:
    """One request, in the server's queue. `pause` is how long the others wait after a 429
    that names no time."""
    with _queues_lock:
        queue = _queues.setdefault(route.url, _Queue())
    with queue.place(route.max_parallel, sleep):
        try:
            return post(route.url, dict(route.headers), json.dumps(body).encode())
        except HTTPError as error:
            asked = _asked_to_wait(error)
            if error.code == 429 or asked:
                queue.pause(_wait(pause, error), waits_itself=route.server is not None or not asked)
            raise


def _with_timeout(post: Post, seconds: float) -> Post:
    """The real transport takes a time limit; a test's stand-in need not."""
    try:
        takes_it = "timeout" in inspect.signature(post).parameters
    except (TypeError, ValueError):
        takes_it = False
    return partial(post, timeout=seconds) if takes_it else post


def send_chat(post: Post, access: ModelAccess, payload: Mapping[str, Any], *,
              sleep: Callable[[float], None] | None = None) -> bytes:
    """Send `payload` to the server of its model and return the reply's body. Whatever
    `post` raises is raised here too, once the retries above are used up."""
    model = payload["model"]
    route = access.route(model)
    if route.server is None:
        return _send(post, route, payload, WAITS[0], sleep)
    post = _with_timeout(post, route.server.timeout)
    body = route.fields(payload)
    if model in access.without_format:
        body.pop("response_format", None)
    dropped, waits = False, iter(WAITS)
    planned = next(waits)
    while True:
        try:
            raw = _send(post, route, body, planned or WAITS[-1], sleep)
        except HTTPError as error:
            if error.code == 400 and "response_format" in body:
                del body["response_format"]
                dropped = True
                continue
            if planned is None or not (error.code == 429 or error.code >= 500):
                raise
            _rest(_wait(planned, error), sleep)
            planned = next(waits, None)
            continue
        if dropped:                            # it was the format, not the request
            access.without_format.add(model)
        return raw
