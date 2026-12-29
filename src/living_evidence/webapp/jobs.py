"""Background runs for long steps.

A step can take tens of minutes, far past what a browser should wait on one
request. So the request starts the step on a worker thread and returns at once;
the page polls the run's state, which includes the same `<store>/.progress.json`
heartbeat the command line writes.

At most one run per project: two concurrent runs would both rewrite the same
files and pay twice for the same model calls.

Each run owns a cost meter, capped at what is left of the project's budget. A
cancel request flags that meter, so no model call starts any more (or, for steps
that call no model, the run stops at its next progress report). The calls in
flight are finished, and the run ends the way a cost cap ends it: work already
finished is kept. Whatever the run spent is added to the
project's ledger under the step's name, however it ends.

Adapted from `webapp/jobs.py` on the lit-search-embase-wos branch.
"""
from __future__ import annotations

import sys
import threading
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

from fastapi import HTTPException

from living_evidence.tools.cost.meter import (
    BudgetExceeded, CostMeter, RunCancelled, metering_in_context,
)
from living_evidence.tools.cost.prices import price_table
from living_evidence.tools.model_servers import served_models
from living_evidence.tools.cost.session import add_spend, total_spent
from living_evidence.tools.progress import finalize_progress, make_emitter
from living_evidence.tools.state.io import load_state, state_path


@dataclass
class Job:
    slug: str
    stage: str
    started: float
    done: bool = False
    error: str | None = None
    result: Any = None
    finished: float | None = None
    cancel_requested: bool = False
    stopped: str | None = None            # "cancelled" | "budget" | None
    spent_usd: float = 0.0
    study_id: str | None = None           # set when the run covers one study only
    meter: CostMeter | None = field(default=None, repr=False)
    thread: threading.Thread | None = field(default=None, repr=False)

    def elapsed(self) -> float:
        return (self.finished or time.time()) - self.started


class RunControl:
    """What a running step gets: a progress reporter that also honours a
    cancel request, and the run's meter."""

    def __init__(self, emit: Callable[[dict], None], meter: CostMeter, job: Job):
        self._emit, self.meter, self._job = emit, meter, job

    @property
    def cancelled(self) -> bool:
        return self._job.cancel_requested

    def on_progress(self, event: dict) -> None:
        if self._job.cancel_requested:
            raise RunCancelled(self.meter.spent_usd)
        self._emit(event)


Runner = Callable[[RunControl], Any]


class JobBusy(RuntimeError):
    def __init__(self, job: Job):
        super().__init__(f"a {job.stage} run is already in progress for {job.slug!r}")
        self.job = job


class BudgetUsedUp(RuntimeError):
    """The project's budget has nothing left, so the run was not started."""


def _remaining_budget(store_dir: Path) -> float | None:
    if not state_path(store_dir).exists():
        return None
    state = load_state(store_dir)
    if state.budget_usd is None:
        return None
    spent = total_spent(state)
    left = round(state.budget_usd - spent, 6)      # no float noise: $1.00 - $0.99 is $0.01
    if left <= 0:
        raise BudgetUsedUp(
            f"The project budget of ${state.budget_usd:.2f} is used up (${spent:.2f} spent). "
            "Raise it on the project page to run a paid step.")
    return left


def _record_spend(store_dir: Path, stage: str, meter: CostMeter) -> None:
    if not meter.to_record or not state_path(store_dir).exists():
        return
    add_spend(store_dir, stage, meter.spent_usd)


class JobRegistry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, Job] = {}

    def get(self, slug: str) -> Job | None:
        """The current or most recent run for this project (None if none ran)."""
        return self._jobs.get(slug)

    def running(self, slug: str) -> Job | None:
        job = self._jobs.get(slug)
        return job if job is not None and not job.done else None

    def start(self, slug: str, stage: str, store_dir: str | Path, run: Runner, *,
              cfg: Mapping[str, Any] | None = None, paid: bool = True,
              study_id: str | None = None) -> Job:
        """Run `run(control)` on a worker thread. Raises JobBusy when this project
        already has a run, and BudgetUsedUp when a paid run's budget has nothing
        left. A free run is never refused for budget, and cannot spend: its meter
        stops any model call before it is sent."""
        store = Path(store_dir)
        with self._lock:
            busy = self.running(slug)
            if busy is not None:
                raise JobBusy(busy)
            cap = _remaining_budget(store) if paid else 0.0
            meter = CostMeter(cap_usd=cap, prices=price_table(cfg), served=served_models(cfg))
            job = Job(slug=slug, stage=stage, started=time.time(), meter=meter,
                      study_id=study_id)
            self._jobs[slug] = job
        if paid:                     # in the terminal the app was started from
            from living_evidence.tools.effective_settings import announce
            from living_evidence.webapp.pipeline import settings_key
            announce(settings_key(stage), dict(cfg or {}), store=store)
        emit = make_emitter(store, quiet=True)
        # Overwrite any stale heartbeat from an earlier run straight away.
        emit({"phase": stage, "i": 0, "n": None, "detail": "starting"})
        control = RunControl(emit, meter, job)

        def target() -> None:
            try:
                with metering_in_context(meter):
                    job.result = run(control)
            except RunCancelled:
                job.stopped = "cancelled"
            except BudgetExceeded as exc:
                job.stopped, job.error = "budget", exc.reason
            except HTTPException as exc:
                job.error = str(exc.detail)
            except Exception as exc:  # shown on the page; full trace in the server log
                job.error = f"{type(exc).__name__}: {exc}"
                traceback.print_exc()
            finally:
                job.spent_usd = meter.spent_usd
                try:
                    _record_spend(store, stage, meter)
                except (OSError, ValueError):
                    traceback.print_exc()
                finalize_progress(store, stage)
                job.finished = time.time()
                job.done = True

        job.thread = threading.Thread(target=target, name=f"le-{stage}-{slug}", daemon=True)
        job.thread.start()
        return job

    def cancel(self, slug: str) -> bool:
        """Ask this project's run to stop; False when nothing is running."""
        job = self.running(slug)
        if job is None:
            return False
        job.cancel_requested = True
        if job.meter is not None:
            job.meter.cancel()
        return True

    def close(self, timeout: float = 60) -> None:
        """The app is closing: cancel what runs, and wait a while for the calls already
        sent, so that they are finished and their cost is recorded."""
        running = [job for job in list(self._jobs.values()) if self.cancel(job.slug)]
        until = time.monotonic() + timeout
        for job in running:
            print(f"Stopping the {job.stage} run of {job.slug}: waiting for the model calls already sent.",
                  file=sys.stderr)
            if job.thread is not None:
                job.thread.join(max(0.0, until - time.monotonic()))

    def wait(self, slug: str, timeout: float = 30) -> Job | None:
        """Block until this project's run finishes (tests, shutdown)."""
        job = self._jobs.get(slug)
        if job is not None and job.thread is not None:
            job.thread.join(timeout)
        return job
