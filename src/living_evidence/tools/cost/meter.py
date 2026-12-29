"""Counting what model calls cost, and stopping a run at a cap.

Every model request made through the agents' default transport passes through
the active meter: it refuses the request once the cap is reached, and records
the cost of each response. Nothing here knows about pipeline stages; the
command line turns a meter on for the length of a command.

Several workers may call at the same time. A call then starts only when the money
left also covers what the calls already sent are expected to cost; what they really
cost is known when they come back, so a run can go over its cap by at most the cost
of the calls that were in flight.
"""
from __future__ import annotations

import contextvars
import json
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from living_evidence.tools.cost.prices import PriceTable, token_cost


# Tokens a call is taken to write until this run has seen what its model writes.
_WRITTEN = 1_000


class BudgetExceeded(BaseException):
    """The cost cap was reached, or a capped run met a call it cannot price.

    Deliberately not an `Exception`. The agents treat any `Exception` from a
    model call as "model unreachable" and carry on with the next item, which
    would turn a cost stop into a long list of fake failures. Like
    KeyboardInterrupt, this must end the run.
    """

    def __init__(self, spent_usd: float, cap_usd: float | None, reason: str | None = None):
        self.spent_usd = spent_usd
        self.cap_usd = cap_usd
        self.reason = reason or (
            f"cost cap reached: ${spent_usd:.2f} spent of ${cap_usd:.2f}")
        super().__init__(self.reason)


class RunCancelled(BudgetExceeded):
    """The person running the step asked it to stop. Raised before the next
    model call (or progress report), so the run ends the way a cost stop does:
    calls in flight are finished, and work already finished is kept."""

    def __init__(self, spent_usd: float = 0.0):
        super().__init__(spent_usd, None, reason="cancelled")


def _usage_tokens(usage: Mapping[str, Any]) -> tuple[float, float]:
    prompt = usage.get("prompt_tokens", usage.get("input_tokens")) or 0
    completion = usage.get("completion_tokens", usage.get("output_tokens")) or 0
    try:
        return float(prompt), float(completion)
    except (TypeError, ValueError):
        return 0.0, 0.0


def _asked_model(request_body: bytes | None) -> Any:
    try:
        return json.loads(request_body or b"{}").get("model")
    except (TypeError, ValueError, AttributeError):
        return None


class CostMeter:
    """Running total of what model calls cost, with an optional cap in USD. `served`
    names the models on a model server, which are priced by the table alone. Safe to
    use from several threads."""

    def __init__(self, cap_usd: float | None = None, prices: PriceTable | None = None,
                 served: Iterable[str] = ()):
        self.cap_usd = cap_usd
        self.spent_usd = 0.0
        self.calls = 0
        self.unpriced_calls = 0
        self.by_model: dict[str, dict[str, float]] = {}
        self._prices = dict(prices or {})
        self._served = frozenset(served)
        self.served_calls = 0
        self.in_flight = 0                        # calls sent and not yet answered
        self._expected = 0.0                      # what those are expected to cost
        self._typical: dict[Any, tuple[int, float]] = {}      # model asked for -> calls, USD
        self._stop: str | None = None             # why no call may start any more
        self._turn = threading.Condition()        # guards all of the above
        self._cancelled = False

    def cancel(self) -> None:
        """Stop the run: no call starts any more, the ones in flight are finished."""
        with self._turn:
            self._cancelled = True
            self._turn.notify_all()

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def check(self) -> None:
        """Call before sending a request. Raises once the run was cancelled or
        the cap has been reached."""
        if self._cancelled:
            raise RunCancelled(self.spent_usd)
        if self._stop is not None:
            raise BudgetExceeded(self.spent_usd, self.cap_usd, self._stop)
        if self.cap_usd is not None and self.spent_usd >= self.cap_usd:
            raise BudgetExceeded(self.spent_usd, self.cap_usd)

    def rest(self, seconds: float) -> None:
        """Wait this long, or raise as soon as no call may start any more."""
        def over() -> bool:
            return (self._cancelled or self._stop is not None
                    or (self.cap_usd is not None and self.spent_usd >= self.cap_usd))
        with self._turn:
            if self._turn.wait_for(over, timeout=seconds):
                self.check()

    def _estimate(self, request_body: bytes | None) -> float:
        """About what a call will cost: by the size of its question and the price table,
        or what this model's calls have cost so far in this run when that is more."""
        try:
            request = json.loads(request_body or b"{}")
            model, limit = request.get("model"), request.get("max_tokens")
        except (TypeError, ValueError, AttributeError):
            return 0.0
        written = min(limit, _WRITTEN) if isinstance(limit, (int, float)) and limit > 0 else _WRITTEN
        by_size = token_cost(model, len(request_body or b"") / 4, written, self._prices) or 0.0
        calls, usd = self._typical.get(model, (0, 0.0))
        return max(by_size, usd / calls if calls else 0.0)

    @contextmanager
    def call(self, request_body: bytes | None) -> Iterator[None]:
        """Around sending one request. Waits while the calls in flight may use up what is
        left of the cap, and raises when no call may start any more. With nothing in
        flight a call starts as long as anything is left, as a run without workers does."""
        estimate = self._estimate(request_body) if self.cap_usd is not None else 0.0
        with self._turn:
            while True:
                self.check()
                if (self.cap_usd is None or not self.in_flight
                        or self.spent_usd + self._expected + estimate <= self.cap_usd):
                    break
                self._turn.wait()
            self.in_flight += 1
            self._expected += estimate
        try:
            yield
        finally:
            with self._turn:
                self.in_flight -= 1
                self._expected = self._expected - estimate if self.in_flight else 0.0
                self._turn.notify_all()

    def record(self, request_body: bytes | None, response_body: bytes) -> None:
        """Add the cost of one finished call.

        The provider's own figure (`usage.cost`, as OpenRouter returns) is used
        when present; otherwise the token counts are priced from the table. A
        response with no usage at all (an error payload) costs nothing. A call
        that used tokens but cannot be priced is counted, and stops a capped
        run: a cap that cannot see a cost cannot be enforced.

        A model server may answer under another name or report a cost of its own, so
        a call to one goes by the model that was asked for and the price table.
        """
        asked = _asked_model(request_body)
        served = asked in self._served
        model = None
        usage: Mapping[str, Any] | None = None
        try:
            parsed = json.loads(response_body)
            if isinstance(parsed, dict):
                model = parsed.get("model")
                if isinstance(parsed.get("usage"), dict):
                    usage = parsed["usage"]
        except (TypeError, ValueError):
            pass
        if served or not model:
            model = asked
        label = str(model or "unknown")

        cost: float | None = 0.0
        if usage is not None:
            reported = usage.get("cost")
            if isinstance(reported, (int, float)) and not isinstance(reported, bool) and not served:
                cost = float(reported)
            else:
                prompt, completion = _usage_tokens(usage)
                cost = (token_cost(model, prompt, completion, self._prices)
                        if prompt or completion else 0.0)

        with self._turn:
            self.calls += 1
            self.served_calls += served
            entry = self.by_model.setdefault(label, {"calls": 0, "usd": 0.0})
            entry["calls"] += 1
            if cost is None:
                self.unpriced_calls += 1
            else:
                self.spent_usd += cost
                entry["usd"] += cost
                calls, usd = self._typical.get(asked, (0, 0.0))
                self._typical[asked] = calls + 1, usd + cost
            if cost is None and self.cap_usd is not None:
                self._stop = (
                    f"no price is known for model {label}, so the cost cap cannot be enforced; "
                    'add it under "pricing" in config.json')
        if cost is None and self.cap_usd is not None:
            raise BudgetExceeded(self.spent_usd, self.cap_usd, self._stop)

    @property
    def to_record(self) -> bool:
        """Whether this run's spend belongs in the project's ledger: it cost something, or
        a model server did the work for nothing, which is recorded as $0."""
        return self.spent_usd > 0 or self.served_calls > 0

    def summary(self) -> dict[str, Any]:
        return {
            "spent_usd": round(self.spent_usd, 4),
            "cap_usd": self.cap_usd,
            "model_calls": self.calls,
            "unpriced_calls": self.unpriced_calls,
            "by_model": {model: {"calls": int(entry["calls"]), "usd": round(entry["usd"], 4)}
                         for model, entry in sorted(self.by_model.items())},
        }


# Two ways to be "the active meter". A command-line run turns one on for the
# whole process. The web app serves several requests at once, so each request
# turns one on for its own context only; that one takes precedence.
_active: CostMeter | None = None
_active_lock = threading.Lock()
_context_meter: contextvars.ContextVar[CostMeter | None] = contextvars.ContextVar(
    "living_evidence_cost_meter", default=None)


def active_meter() -> CostMeter | None:
    return _context_meter.get() or _active


def activate(meter: CostMeter | None) -> None:
    global _active
    with _active_lock:
        _active = meter


def deactivate() -> None:
    activate(None)


@contextmanager
def metering(meter: CostMeter) -> Iterator[CostMeter]:
    """Route every model call through `meter` for the length of the block."""
    previous = active_meter()
    activate(meter)
    try:
        yield meter
    finally:
        activate(previous)


@contextmanager
def metering_in_context(meter: CostMeter) -> Iterator[CostMeter]:
    """Route model calls made in the current context (one web request) through
    `meter`, without affecting calls made elsewhere in the process."""
    token = _context_meter.set(meter)
    try:
        yield meter
    finally:
        _context_meter.reset(token)


def metered_send(send: Callable[[str, dict, bytes], bytes],
                 url: str, headers: dict, body: bytes) -> bytes:
    """Send one model request through the active meter, if there is one."""
    meter = active_meter()
    if meter is None:
        return send(url, headers, body)
    with meter.call(body):
        raw = send(url, headers, body)
        meter.record(body, raw)
    return raw
