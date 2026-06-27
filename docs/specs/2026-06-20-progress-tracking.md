# Progress Tracking for Long-Running Phases — Design

> **Status (2026-06-20):** Design approved. NOT yet implemented. Adds live per-item progress (stderr + a pollable heartbeat file) to the long pipeline phases so a backgrounded run is no longer opaque.

**Goal:** During slow phases (extract, normalize, fidelity, refresh), emit per-item progress — `extract: 3/11 — s_xxx` — to stderr AND to a pollable `<store>/.progress.json` heartbeat, so a foreground run shows live progress and a backgrounded run answers a mid-run `status`.

**Why now:** Extracting 11 full-text studies via `refresh` ran for minutes with zero visible output; a mid-run `status` showed nothing (the CLI emits one final JSON, and a backgrounded pipe buffers). The user can't tell "starting" from "stuck." Per-item progress + a heartbeat the orchestrator can read fixes both.

## Decisions (locked in discussion 2026-06-20)

1. **Surface = both.** Human stderr lines (live foreground) AND an atomic `<store>/.progress.json` heartbeat (pollable mid-run, even when backgrounded). stdout stays the single final JSON — the skill's parse contract is untouched.
2. **Scope = all long runners + refresh stages.** `run_extract` (per study), `run_normalize` (per claim, bucketed), `run_fidelity` (per study), and `run_refresh` (per stage, threading the same emitter into sub-runners).
3. **Mechanism = injected callback (codebase idiom).** Each runner gains a keyword-only `on_progress: Callable = _noop`. The default no-op keeps all existing call sites + tests working. The CLI wires the real emitter; tests pass a recording fake.
4. **Robustness.** Progress NEVER breaks a run: the emitter swallows its own I/O errors; the heartbeat is written atomically (temp + `os.replace`).

## Architecture & components

### `tools/progress.py` (new; `tools/` layer, stdlib only)

```python
def _noop(event: dict) -> None: ...

def make_emitter(store_dir, *, quiet: bool = False, now=None):
    """Return on_progress(event: dict) -> None that:
       - unless quiet, writes a one-line human summary to stderr;
       - atomically writes the latest event (+ recent ring + pct + updated) to
         <store>/.progress.json.
       Any internal OSError/ValueError is swallowed (progress never aborts a run)."""
```

- The returned closure keeps a `recent` ring (last 8 human lines) in its own state across calls within one run.
- `now` is an injected clock (callable returning an ISO-8601 UTC string); the real emitter defaults to `datetime.now(timezone.utc).isoformat()`, tests inject a fixed value (the repo's time-injection pattern — no bare `Date.now`/`datetime.now()` in test paths).
- Human line format: `f"{phase}: {i}/{n}" + (f" — {item}" if item else "") + (f" {detail}" if detail else "")`.

### Heartbeat schema `<store>/.progress.json`

```json
{
  "phase": "extract",
  "i": 3,
  "n": 11,
  "item": "s_28519a0bc6",
  "detail": null,
  "pct": 27,
  "updated": "2026-06-20T18:04:11+00:00",
  "done": false,
  "recent": ["refresh 2/7 — extract", "extract 1/11", "extract 2/11", "extract 3/11"]
}
```
- `pct = round(100 * i / n)` when `n > 0`, else `null`.
- `recent` caps at 8 entries (FIFO ring).
- Terminal frame (written by the CLI after a command finishes): `{"phase": <p>, "i": n, "n": n, "done": true, "updated": ...}` so a post-run poll reads "done", not a stale mid-frame.
- The file is never deleted (cheap, under gitignored `stores/`); the next run overwrites it.

### Runner changes (each gains keyword-only `on_progress: Callable = _noop`)

- **`run_extract`** (`tools/pipeline/extract_run.py`): materialize the study list, `n = len(studies)`; emit `{"phase":"extract","i":k,"n":n,"item":study_id}` once per study (k from 1). An initial `i=0` frame announces the count.
- **`run_normalize`** (`tools/pipeline/normalize_run.py`): `n = len(claim files)`; emit a bucketed frame every `max(1, n//20)` claims plus a final frame at `i==n` (`phase="normalize"`). Per-claim would be too chatty at 160 claims.
- **`run_fidelity`** (`tools/fidelity/run.py`): `n = len(studies)`; emit per study (`phase="fidelity"`).
- **`run_refresh`** (`tools/pipeline/refresh.py`): emit a stage frame `{"phase":"refresh","i":s,"n":total_stages,"item":stage_name}` before each stage; pass the **same** `on_progress` into the sub-runner thunks so their per-item frames overwrite the stage frame (deepest-activity wins; `recent` preserves the trail). `run_refresh` gains `on_progress` and forwards it.

### CLI (`tools/schema/cli.py`)

- `extract`, `normalize`, `fidelity`, `refresh` each: build `on_progress = make_emitter(args.store, quiet=args.quiet)`, pass it to the runner, and after the runner returns write the terminal `done:true` frame (a tiny helper `finalize_progress(store, phase, n, now)` in `progress.py`).
- Add `--quiet` to those four subparsers (suppresses stderr; heartbeat still written).
- For `refresh`, the existing sub-stage thunks (`_extract`, `_normalize`, …) must forward `on_progress` to their inner runner calls.
- stdout unchanged (final JSON).

### `status` integration

- `status` reads `<store>/.progress.json` if present; when `done` is false and `updated` is recent, prints a `running:` line above the phase table: `running: extract 7/11 (64%), updated 12s ago`. Absent file → no line. This is what makes a mid-run `status` finally informative. (The skill's `status` presentation mirrors this.)

## Error handling
- The emitter wraps its stderr write and its file write in `try/except (OSError, ValueError): pass` — a heartbeat failure (disk full, bad path, serialization) silently drops that frame; the run continues.
- Runners call `on_progress(event)` directly; since the default is `_noop` and the real emitter is self-protecting, no runner needs its own try/except around progress.
- Atomic write (temp file + `os.replace`) guarantees a concurrent `status` read never sees a partial file.
- `--quiet` suppresses only stderr; the heartbeat file still updates (background polling works under quiet).

## Backward compatibility
- All new `on_progress` params are keyword-only with `_noop` default → every existing call site + all 448 tests pass unchanged.
- stdout final-JSON contract unchanged; only stderr + the sidecar file are added.

## Testing (TDD, offline; inject a fixed `now` and a recording callback)
1. `make_emitter` writes a correct frame to `<store>/.progress.json` (`phase/i/n/item/pct/updated`); `recent` ring caps at 8; `quiet=True` → file written, no stderr (capsys asserts empty stderr).
2. Emitter swallows a write error: point it at an unwritable store path → calling the returned closure does NOT raise.
3. `run_extract` with a recording `on_progress` (list-append) → one frame per study, correct ascending `i`, `n == study count`, `phase=="extract"`; and the `_noop` default path (no callback passed) still completes.
4. `run_normalize` bucketed: with `n` claims, frames appear at the bucket cadence and a final frame has `i == n`.
5. `run_fidelity`: one frame per study, `phase=="fidelity"`.
6. `run_refresh`: emits a stage frame per stage with `item == stage_name`; assert the emitter is forwarded into a sub-runner (e.g. a fake sub-stage records that it received a non-`_noop` callback).
7. `finalize_progress` writes a terminal frame with `done: true` and `i == n`.
8. `status` shows the `running:` line when `.progress.json` exists with `done:false`, and omits it when the file is absent.

## Out of scope
- A TUI / progress bar (stderr line + sidecar file are enough).
- Streaming sub-token progress from the LLM extractor (per-study granularity is the unit).
- Persisting progress into `state.json` (kept a separate sidecar so it never bloats or races the ledger).
- ETA estimation (i/n + pct is enough; per-item timing variance makes ETA noise).
- A `--watch`/`progress` poll subcommand (a plain `status` read of the file covers it).

## Reused interfaces
Atomic-write pattern from `tools/state/io.py` (temp + `os.replace`); time-injection convention (injected `now`); the per-item loops already in `run_extract`/`run_normalize`/`run_fidelity`/`run_refresh`; CLI subparser pattern + the `refresh` stage thunks (`tools/schema/cli.py`); `status` renderer. No schema change; no ledger phase.
