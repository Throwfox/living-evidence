"""Background jobs for long-running stages (find, extract).

A stage can take tens of minutes (one paper = chunks x three LLM calls, then a
verifier call per claim), far past what a browser should wait on a single POST.
So the POST starts the stage on a worker thread and returns at once; the page
polls `/store/<slug>/progress`, which reads the job's state plus the same
`<store>/.progress.json` heartbeat the CLI writes.

At most one job runs per store: two concurrent runs would both rewrite the
same studies/claims (and pay twice for the same LLM calls).
"""
from __future__ import annotations

import threading
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from fastapi import HTTPException

from living_evidence.tools.progress import finalize_progress, make_emitter

Runner = Callable[[Callable[[dict], None]], Any]


@dataclass
class Job:
    slug: str
    stage: str
    started: float
    done: bool = False
    error: str | None = None
    result: Any = None
    finished: float | None = None
    thread: threading.Thread | None = field(default=None, repr=False)

    def elapsed(self) -> float:
        return (self.finished or time.time()) - self.started


class JobBusy(RuntimeError):
    def __init__(self, job: Job):
        super().__init__(f"a {job.stage} run is already in progress for {job.slug!r}")
        self.job = job


class JobRegistry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, Job] = {}

    def get(self, slug: str) -> Job | None:
        """The current or most recent job for this store (None if none ran)."""
        return self._jobs.get(slug)

    def running(self, slug: str) -> Job | None:
        job = self._jobs.get(slug)
        return job if job is not None and not job.done else None

    def start(self, slug: str, stage: str, store_dir: str | Path, run: Runner) -> Job:
        """Run `run(on_progress)` on a worker thread; raise JobBusy if this
        store already has a job running."""
        with self._lock:
            busy = self.running(slug)
            if busy is not None:
                raise JobBusy(busy)
            job = Job(slug=slug, stage=stage, started=time.time())
            self._jobs[slug] = job
        on_progress = make_emitter(store_dir)
        # Overwrite any stale heartbeat from an earlier run straight away.
        on_progress({"phase": stage, "i": 0, "n": None, "detail": "starting"})

        def target() -> None:
            try:
                job.result = run(on_progress)
            except HTTPException as exc:
                job.error = str(exc.detail)
            except Exception as exc:  # surfaced on the page, full trace in the server log
                job.error = f"{type(exc).__name__}: {exc}"
                traceback.print_exc()
            finally:
                finalize_progress(store_dir, stage)
                job.finished = time.time()
                job.done = True

        job.thread = threading.Thread(target=target, name=f"le-{stage}-{slug}", daemon=True)
        job.thread.start()
        return job

    def wait(self, slug: str, timeout: float = 30) -> Job | None:
        """Block until this store's job finishes (tests / shutdown)."""
        job = self._jobs.get(slug)
        if job is not None and job.thread is not None:
            job.thread.join(timeout)
        return job
