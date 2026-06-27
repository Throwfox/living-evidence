# Progress Tracking Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Emit live per-item progress (human stderr line + an atomic `<store>/.progress.json` heartbeat) from the long pipeline phases so a backgrounded run is pollable and a foreground run shows momentum.

**Architecture:** A new `tools/progress.py` provides `make_emitter` (returns an `on_progress(event)` closure) + `finalize_progress`. Each long runner (`run_extract`/`run_normalize`/`run_fidelity`/`run_refresh`) gains a keyword-only `on_progress: Callable = _noop` and calls it per item. The CLI wires the real emitter, adds `--quiet`, finalizes after each run, and `status` reads the heartbeat for a live `running:` line. stdout's final-JSON contract is untouched.

**Tech Stack:** Python 3, stdlib (`json`/`os`/`sys`/`datetime`), pytest. Repo `~/workspace/living-evidence` (`.venv`). Run tests with `.venv/bin/pytest`.

## Global Constraints

- **Progress NEVER breaks a run:** the emitter swallows its own `OSError`/`ValueError`/`TypeError`; a heartbeat failure silently drops that frame.
- **Atomic heartbeat write:** temp file + `os.replace` (the `tools/state/io.py` pattern) so a concurrent `status` read never sees a partial file.
- **stdout unchanged:** progress goes only to stderr + `<store>/.progress.json`. The single-final-JSON contract the skill parses is preserved.
- **No call-site breaks:** every new `on_progress` param is keyword-only with `_noop` default → all 448 existing tests pass unchanged.
- **`--quiet`** suppresses only stderr; the heartbeat file still updates.
- **Time injection:** `make_emitter`/`finalize_progress` take `now` (a callable returning an ISO-8601 string), defaulting to UTC; tests inject a fixed clock (no bare `datetime.now()` in test assertions).
- No schema change, no ledger phase. Solo commits directly to `master`. Author `Bian, Jiang`. Baseline: 448 tests passing.

---

### Task 1: `tools/progress.py` — emitter + finalizer

**Files:**
- Create: `src/living_evidence/tools/progress.py`
- Test: `tests/test_progress.py`

**Interfaces:**
- Consumes: nothing (stdlib only).
- Produces: `_noop(event: dict) -> None`; `make_emitter(store_dir, *, quiet=False, now=_utc_now) -> Callable[[dict], None]`; `finalize_progress(store_dir, phase: str, *, now=_utc_now) -> None`. The emitter writes `<store_dir>/.progress.json` with keys `phase,i,n,item,detail,pct,updated,done,recent`.

- [ ] **Step 1: Write the failing tests**

```python
import json
from pathlib import Path
from living_evidence.tools.progress import make_emitter, finalize_progress, _noop

FIXED = "2026-06-20T12:00:00+00:00"
def _clock():
    return FIXED


def test_emitter_writes_frame(tmp_path, capsys):
    emit = make_emitter(tmp_path, now=_clock)
    emit({"phase": "extract", "i": 3, "n": 11, "item": "s_x"})
    frame = json.loads((tmp_path / ".progress.json").read_text())
    assert frame["phase"] == "extract" and frame["i"] == 3 and frame["n"] == 11
    assert frame["item"] == "s_x" and frame["pct"] == 27
    assert frame["done"] is False and frame["updated"] == FIXED
    assert capsys.readouterr().err.strip() == "extract: 3/11 — s_x"


def test_recent_ring_caps_at_8(tmp_path):
    emit = make_emitter(tmp_path, now=_clock, quiet=True)
    for k in range(1, 11):
        emit({"phase": "normalize", "i": k, "n": 10})
    frame = json.loads((tmp_path / ".progress.json").read_text())
    assert len(frame["recent"]) == 8
    assert frame["recent"][-1] == "normalize: 10/10"


def test_quiet_suppresses_stderr_but_writes_file(tmp_path, capsys):
    emit = make_emitter(tmp_path, now=_clock, quiet=True)
    emit({"phase": "fidelity", "i": 1, "n": 2, "item": "s_y"})
    assert capsys.readouterr().err == ""
    assert (tmp_path / ".progress.json").exists()


def test_emitter_swallows_write_error(tmp_path):
    # store_dir is a FILE, so writing <file>/.progress.json fails — must not raise
    f = tmp_path / "not-a-dir"
    f.write_text("x")
    emit = make_emitter(f, now=_clock)
    emit({"phase": "extract", "i": 1, "n": 1})   # no exception


def test_pct_none_when_n_zero(tmp_path):
    emit = make_emitter(tmp_path, now=_clock, quiet=True)
    emit({"phase": "extract", "i": 0, "n": 0})
    assert json.loads((tmp_path / ".progress.json").read_text())["pct"] is None


def test_finalize_writes_done(tmp_path):
    finalize_progress(tmp_path, "extract", now=_clock)
    frame = json.loads((tmp_path / ".progress.json").read_text())
    assert frame["done"] is True and frame["phase"] == "extract" and frame["updated"] == FIXED


def test_noop_returns_none():
    assert _noop({"phase": "x"}) is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_progress.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'living_evidence.tools.progress'`.

- [ ] **Step 3: Write the implementation**

Create `src/living_evidence/tools/progress.py`:

```python
"""Live progress for long pipeline phases: a human stderr line + an atomic
<store>/.progress.json heartbeat a `status` can poll mid-run. Progress NEVER
breaks a run — the emitter swallows its own I/O errors.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable


def _noop(event: dict) -> None:
    """Default progress callback: does nothing."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _human(event: dict) -> str:
    phase = event.get("phase", "?")
    i, n = event.get("i"), event.get("n")
    line = f"{phase}: {i}/{n}" if n else f"{phase}: {i}"
    if event.get("item"):
        line += f" — {event['item']}"
    if event.get("detail"):
        line += f" {event['detail']}"
    return line


def _atomic_write(path: Path, frame: dict) -> None:
    tmp = path.parent / (path.name + ".tmp")
    tmp.write_text(json.dumps(frame, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def make_emitter(store_dir, *, quiet: bool = False,
                 now: Callable[[], str] = _utc_now) -> Callable[[dict], None]:
    """Return on_progress(event) that writes a human stderr line (unless quiet)
    and atomically rewrites <store>/.progress.json with the latest event plus a
    recent ring (cap 8), pct, and updated timestamp. All I/O errors swallowed."""
    path = Path(store_dir) / ".progress.json"
    recent: list[str] = []

    def on_progress(event: dict) -> None:
        try:
            line = _human(event)
            recent.append(line)
            del recent[:-8]
            if not quiet:
                print(line, file=sys.stderr, flush=True)
            i, n = event.get("i"), event.get("n")
            pct = (round(100 * i / n)
                   if isinstance(i, int) and isinstance(n, int) and n else None)
            _atomic_write(path, {
                "phase": event.get("phase"), "i": i, "n": n,
                "item": event.get("item"), "detail": event.get("detail"),
                "pct": pct, "updated": now(), "done": False, "recent": list(recent)})
        except (OSError, ValueError, TypeError):
            pass

    return on_progress


def finalize_progress(store_dir, phase: str, *, now: Callable[[], str] = _utc_now) -> None:
    """Write a terminal done:true frame so a post-run poll reads 'done'."""
    try:
        _atomic_write(Path(store_dir) / ".progress.json",
                      {"phase": phase, "done": True, "updated": now()})
    except (OSError, ValueError, TypeError):
        pass
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_progress.py -v`
Expected: PASS (7 tests).

- [ ] **Step 5: Commit**

```bash
cd ~/workspace/living-evidence
git add src/living_evidence/tools/progress.py tests/test_progress.py
git commit -m "$(cat <<'EOF'
feat: progress emitter + finalizer (tools/progress)

make_emitter -> on_progress closure: human stderr line + atomic
<store>/.progress.json heartbeat (latest + recent ring + pct). Swallows
its own I/O errors; finalize_progress writes the terminal done frame.

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_014XgmvTkQ6UjnQ3ypwFuBtE
EOF
)"
```

---

### Task 2: Instrument `run_extract`, `run_normalize`, `run_fidelity`

**Files:**
- Modify: `src/living_evidence/tools/pipeline/extract_run.py` (`run_extract` signature + the `for study_path in sorted(...)` loop ~line 135)
- Modify: `src/living_evidence/tools/pipeline/normalize_run.py` (`run_normalize` signature + the `for cf in sorted(...)` loop ~line 57)
- Modify: `src/living_evidence/tools/fidelity/run.py` (`run_fidelity` signature + the `for sf in sorted(...)` loop ~line 78)
- Test: `tests/test_progress_runners.py`

**Interfaces:**
- Consumes: `_noop` from `living_evidence.tools.progress`.
- Produces: each runner accepts a new keyword-only `on_progress: Callable = _noop` and calls it per item — `run_extract`/`run_fidelity` once per study (`{"phase":<p>,"i":k,"n":n,"item":<study_id>}`, k from 1, plus an initial `i=0` frame for extract), `run_normalize` bucketed every `max(1, n//20)` claims plus a final frame at `i==n` (`{"phase":"normalize","i":k,"n":n}`).

- [ ] **Step 1: Write the failing tests**

```python
from pathlib import Path
from living_evidence.tools.pipeline.extract_run import run_extract
from living_evidence.tools.pipeline.normalize_run import run_normalize
from living_evidence.tools.fidelity.run import run_fidelity
from living_evidence.tools.extract.extractor import FakeExtractor
from living_evidence.tools.fidelity.judge import FakeFidelityJudge
from living_evidence.tools.normalize.normalizer import FakeNormalizer
from living_evidence.tools.schema.mdio import write_md, write_node
from living_evidence.tools.schema.models import Study, Claim, Facet, VenueType

_DRAFT = {
    "population": {"label": "adults", "quote": "adults", "confidence": 0.9},
    "intervention": {"label": "semaglutide", "quote": "sema", "confidence": 0.9},
    "outcome": {"label": "CRC incidence", "quote": "CRC", "confidence": 0.9},
    "finding": {"effect": "HR", "value": 0.82, "ci": [0.71, 0.95], "quote": "HR 0.82"},
    "_review": [],
}


def _study(store, sid, pmid):
    write_md(Study(study_id=sid, venue_type=VenueType.peer_reviewed_journal,
                   identifiers={"pmid": pmid}, title="t", study_type="primary"),
             store / "studies" / f"{sid}.json", body="abstract")


def test_run_extract_emits_per_study(tmp_path):
    (tmp_path / "studies").mkdir(); (tmp_path / "fulltext").mkdir()
    for sid in ("s_aaa1111111", "s_bbb2222222"):
        _study(tmp_path, sid, sid[-7:])
        (tmp_path / "fulltext" / f"{sid}.txt").write_text("Full text HR 0.82 CRC.")
    events = []
    run_extract(tmp_path, FakeExtractor([_DRAFT, _DRAFT]), scope="x", fetch=None,
                on_progress=events.append)
    extract_events = [e for e in events if e["phase"] == "extract"]
    assert extract_events[0]["i"] == 0 and extract_events[0]["n"] == 2     # initial
    assert [e["i"] for e in extract_events if e["i"] > 0] == [1, 2]
    assert all(e["n"] == 2 for e in extract_events)


def test_run_extract_default_noop_still_runs(tmp_path):
    (tmp_path / "studies").mkdir(); (tmp_path / "fulltext").mkdir()
    _study(tmp_path, "s_ccc3333333", "3333333")
    (tmp_path / "fulltext" / "s_ccc3333333.txt").write_text("full text")
    r = run_extract(tmp_path, FakeExtractor([_DRAFT]), fetch=None)   # no on_progress
    assert r["studies_extracted"] == 1


def test_run_normalize_emits_bucketed_with_final(tmp_path):
    (tmp_path / "claims").mkdir()
    for k in range(5):
        write_node(Claim(claim_id=f"c_{k:08d}", study_id="s_1", frame="PICO",
                         intervention=Facet(label="x"), outcome=Facet(label="y"),
                         population=Facet(label="z")),
                   tmp_path / "claims" / f"c_{k:08d}.json")
    events = []
    run_normalize(tmp_path, FakeNormalizer(), vocab_root=tmp_path / "vocab",
                  on_progress=events.append)
    norm = [e for e in events if e["phase"] == "normalize"]
    assert norm and norm[-1]["i"] == 5 and norm[-1]["n"] == 5      # final frame at i==n


def test_run_fidelity_emits_per_study(tmp_path):
    (tmp_path / "studies").mkdir(); (tmp_path / "claims").mkdir()
    for sid in ("s_d1", "s_d2"):
        _study(tmp_path, sid, sid)
    events = []
    run_fidelity(tmp_path, FakeFidelityJudge(), now="2026-06-20T00:00:00+00:00",
                 on_progress=events.append)
    fid = [e for e in events if e["phase"] == "fidelity"]
    assert [e["i"] for e in fid] == [1, 2] and all(e["n"] == 2 for e in fid)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_progress_runners.py -v`
Expected: FAIL — `TypeError: run_extract() got an unexpected keyword argument 'on_progress'`.

- [ ] **Step 3: Instrument the three runners**

**`extract_run.py`** — add the import near the top: `from living_evidence.tools.progress import _noop`. Add `on_progress: Callable = _noop` as a new keyword-only parameter to `run_extract` (after the existing keyword params; `Callable` is already importable via `from typing import Callable` — add it if missing). Replace the loop header `for study_path in sorted(studies_dir.glob("s_*.json")):` with a materialized, enumerated form that emits:

```python
    study_paths = sorted(studies_dir.glob("s_*.json"))
    on_progress({"phase": "extract", "i": 0, "n": len(study_paths)})
    for _k, study_path in enumerate(study_paths, 1):
        on_progress({"phase": "extract", "i": _k, "n": len(study_paths),
                     "item": study_path.stem})
        # ... existing loop body unchanged ...
```

**`normalize_run.py`** — add `from living_evidence.tools.progress import _noop` and `from typing import Callable` (if absent). Add `on_progress: Callable = _noop` keyword-only param to `run_normalize`. Replace `for cf in sorted(claims_dir.glob("c_*.json")):` with:

```python
    claim_files = sorted(claims_dir.glob("c_*.json"))
    _n = len(claim_files)
    _bucket = max(1, _n // 20)
    for _k, cf in enumerate(claim_files, 1):
        if _k % _bucket == 0 or _k == _n:
            on_progress({"phase": "normalize", "i": _k, "n": _n})
        # ... existing loop body unchanged ...
```

**`fidelity/run.py`** — add `from living_evidence.tools.progress import _noop` and `from typing import Callable` (if absent). Add `on_progress: Callable = _noop` keyword-only param to `run_fidelity`. Replace `for sf in sorted((store / "studies").glob("s_*.json")):` with:

```python
    study_files = sorted((store / "studies").glob("s_*.json"))
    _n = len(study_files)
    for _k, sf in enumerate(study_files, 1):
        on_progress({"phase": "fidelity", "i": _k, "n": _n, "item": sf.stem})
        # ... existing loop body unchanged ...
```

(Each loop body keeps using its original variable name — `study_path`, `cf`, `sf` — so no other lines change.)

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_progress_runners.py -v`
Expected: PASS (4 tests).

- [ ] **Step 5: Run the affected suites for no regression**

Run: `.venv/bin/pytest tests/test_extract_run.py tests/test_normalize_run.py tests/test_fidelity_run.py -q`
Expected: PASS (unchanged — `_noop` default).

- [ ] **Step 6: Commit**

```bash
cd ~/workspace/living-evidence
git add src/living_evidence/tools/pipeline/extract_run.py src/living_evidence/tools/pipeline/normalize_run.py src/living_evidence/tools/fidelity/run.py tests/test_progress_runners.py
git commit -m "$(cat <<'EOF'
feat: per-item progress in extract/normalize/fidelity runners

Keyword-only on_progress (default _noop): run_extract + run_fidelity emit
per study, run_normalize bucketed + final. No call-site changes.

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_014XgmvTkQ6UjnQ3ypwFuBtE
EOF
)"
```

---

### Task 3: Instrument `run_refresh` with stage frames

**Files:**
- Modify: `src/living_evidence/tools/pipeline/refresh.py` (`run_refresh` signature + the find call ~line 42 and the `for name, fn, hard in tail_stages` loop ~line 58)
- Test: `tests/test_progress_refresh.py`

**Interfaces:**
- Consumes: `_noop` from `living_evidence.tools.progress`.
- Produces: `run_refresh(...)` accepts a new keyword-only `on_progress: Callable = _noop` and emits one stage frame before each stage — `{"phase":"refresh","i":s,"n":total,"item":stage_name}` where `total = 1 + len(tail_stages)`, `s=1` is `"find"`, and tail stages are `s=2..total` using each stage's `name`. (Forwarding the emitter into the sub-runners is done by the CLI thunks in Task 4; `run_refresh` only emits the stage-level frames.)

- [ ] **Step 1: Write the failing test**

```python
from living_evidence.tools.pipeline.refresh import run_refresh
from living_evidence.tools.state.io import state_path, load_state, save_state
from living_evidence.tools.state.ledger import new_state


def _init_state(tmp_path):
    st = new_state(str(tmp_path), query="q")
    save_state(st, tmp_path)


def test_run_refresh_emits_stage_frames(tmp_path):
    _init_state(tmp_path)
    events = []
    tail = [("extract", lambda: {"ok": 1}, True),
            ("dashboard", lambda: {"ok": 2}, False)]
    run_refresh(tmp_path, now="2026-06-20T00:00:00+00:00",
                find_fn=lambda mindate: {"accepted": 0},
                tail_stages=tail, on_progress=events.append)
    refresh = [e for e in events if e["phase"] == "refresh"]
    assert [(e["i"], e["item"]) for e in refresh] == [
        (1, "find"), (2, "extract"), (3, "dashboard")]
    assert all(e["n"] == 3 for e in refresh)


def test_run_refresh_default_noop(tmp_path):
    _init_state(tmp_path)
    out = run_refresh(tmp_path, now="2026-06-20T00:00:00+00:00",
                      find_fn=lambda mindate: {"accepted": 0}, tail_stages=[])
    assert "stages" in out and out["stages"]["find"] == {"accepted": 0}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_progress_refresh.py -v`
Expected: FAIL — `TypeError: run_refresh() got an unexpected keyword argument 'on_progress'`.

- [ ] **Step 3: Instrument `run_refresh`**

In `refresh.py`: add `from living_evidence.tools.progress import _noop` (top). Add `on_progress: Callable = _noop` as a keyword-only param to `run_refresh` (`Callable` is already imported). At the start of the body compute `total = 1 + len(tail_stages)`. Emit the find frame immediately before `results["find"] = find_fn(mindate)`:

```python
    total = 1 + len(tail_stages)
    on_progress({"phase": "refresh", "i": 1, "n": total, "item": "find"})
    try:
        results["find"] = find_fn(mindate)
    ...
```

And emit a stage frame inside the tail loop, before calling each `fn()`:

```python
    for _idx, (name, fn, hard) in enumerate(tail_stages, 2):
        on_progress({"phase": "refresh", "i": _idx, "n": total, "item": name})
        try:
            results[name] = fn()
        ...
```

(The rest of the function is unchanged.)

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_progress_refresh.py -v`
Expected: PASS (2 tests).

- [ ] **Step 5: Run the refresh suite for no regression**

Run: `.venv/bin/pytest tests/test_p5_refresh.py -q`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
cd ~/workspace/living-evidence
git add src/living_evidence/tools/pipeline/refresh.py tests/test_progress_refresh.py
git commit -m "$(cat <<'EOF'
feat: stage-level progress frames in run_refresh

Keyword-only on_progress (default _noop) emits {phase:refresh,i,n,item:stage}
before find and each tail stage. Sub-runner forwarding wired by the CLI.

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_014XgmvTkQ6UjnQ3ypwFuBtE
EOF
)"
```

---

### Task 4: CLI wiring (`--quiet`, emitter, finalize, refresh forwarding) + `status` running line

**Files:**
- Modify: `src/living_evidence/tools/schema/cli.py` (subparsers `p_extract`~92, `p_normalize`~96, `p_fid`~111, `p_refresh`~119; handlers `extract`~354, `normalize`~415, `fidelity`~488, `refresh`~526; `status` text block ~225-240)
- Test: `tests/test_progress_cli.py`

**Interfaces:**
- Consumes: `make_emitter`, `finalize_progress` from `living_evidence.tools.progress`; the now-instrumented runners (Tasks 2-3).
- Produces: the four long subcommands accept `--quiet`, build `on_progress = make_emitter(args.store, quiet=args.quiet)`, pass `on_progress=on_progress` to their runner (and, for `refresh`, into each sub-runner thunk), and call `finalize_progress(args.store, "<phase>")` after the runner returns. `status` text output shows a `running: <phase> <i>/<n> (<pct>%), updated <s>s ago` line when `<store>/.progress.json` exists with `done:false`.

- [ ] **Step 1: Write the failing tests**

```python
import json
from pathlib import Path
from living_evidence.tools.schema.cli import main


def test_extract_subparser_accepts_quiet():
    # argparse must not reject --quiet on extract (it errors before any network if missing)
    import argparse
    from living_evidence.tools.schema import cli
    # building the parser is internal; assert via main() arg parse: a bad store still
    # gets past arg parsing (fails later on missing config/keys), proving --quiet parsed.
    rc = main(["extract", "--store", "/nonexistent-store-xyz", "--config",
               "/nonexistent-config-xyz", "--quiet"])
    assert rc == 1   # reached the handler (no openrouter_api_key), not an argparse exit


def test_status_shows_running_line(tmp_path, capsys):
    # seed a state + an in-progress heartbeat
    from living_evidence.tools.state.io import save_state
    from living_evidence.tools.state.ledger import new_state
    save_state(new_state(str(tmp_path), query="q"), tmp_path)
    (tmp_path / ".progress.json").write_text(json.dumps({
        "phase": "extract", "i": 7, "n": 11, "pct": 64, "done": False,
        "updated": "2026-06-20T12:00:00+00:00"}))
    main(["status", "--store", str(tmp_path), "--format", "text"])
    out = capsys.readouterr().out
    assert "running: extract 7/11 (64%)" in out


def test_status_no_running_line_when_absent(tmp_path, capsys):
    from living_evidence.tools.state.io import save_state
    from living_evidence.tools.state.ledger import new_state
    save_state(new_state(str(tmp_path), query="q"), tmp_path)
    main(["status", "--store", str(tmp_path), "--format", "text"])
    assert "running:" not in capsys.readouterr().out
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_progress_cli.py -v`
Expected: FAIL — `test_extract_subparser_accepts_quiet` exits 2 (argparse: unrecognized `--quiet`); `test_status_shows_running_line` fails (no `running:` line).

- [ ] **Step 3: Add `--quiet` to the four subparsers**

After each of `p_extract`, `p_normalize`, `p_fid`, `p_refresh`'s existing args, add:

```python
    p_extract.add_argument("--quiet", action="store_true", help="suppress stderr progress (heartbeat still written)")
```
(and the analogous line for `p_normalize`, `p_fid`, `p_refresh`).

- [ ] **Step 4: Wire the emitter into the four handlers**

Add near the top of `cli.py` handlers' imports usage: `from living_evidence.tools.progress import make_emitter, finalize_progress` (import lazily inside each handler, matching the file's style).

**`extract` handler** (~line 405): build the emitter and pass it; finalize after:

```python
        from living_evidence.tools.progress import make_emitter, finalize_progress
        on_progress = make_emitter(args.store, quiet=args.quiet)
        result = run_extract(args.store, extractor, scope=scope,
                             fetch=pubmed._default_fetch, api_key=api_key,
                             verifier=verifier, on_progress=on_progress)
        finalize_progress(args.store, "extract")
```

**`normalize` handler** (~line 415 block, where it calls `run_normalize`): 

```python
        from living_evidence.tools.progress import make_emitter, finalize_progress
        on_progress = make_emitter(args.store, quiet=args.quiet)
        result = run_normalize(args.store, normalizer, on_progress=on_progress)
        finalize_progress(args.store, "normalize")
```

**`fidelity` handler** (~line 511):

```python
        from living_evidence.tools.progress import make_emitter, finalize_progress
        on_progress = make_emitter(args.store, quiet=args.quiet)
        result = run_fidelity(args.store, judge, now=_now(), on_progress=on_progress)
        finalize_progress(args.store, "fidelity")
```

**`refresh` handler** (~line 526): build the emitter BEFORE the thunks (so they capture it), forward it into the sub-runners inside the thunks, pass it to `run_refresh`, and finalize after. Specifically, immediately after `or_key = cfg.get("openrouter_api_key")` (~line 563) add:

```python
        from living_evidence.tools.progress import make_emitter, finalize_progress
        on_progress = make_emitter(args.store, quiet=args.quiet)
```
Then in the thunks, forward it:
- in `_extract`, change the `run_extract(...)` call to add `on_progress=on_progress`.
- in `_normalize`, change `run_normalize(args.store, normalizer)` to `run_normalize(args.store, normalizer, on_progress=on_progress)`.
- in `_fidelity`, change `run_fidelity(args.store, judge, now=_now())` to add `on_progress=on_progress`.
And change the `run_refresh(...)` call (~line 677) to add `on_progress=on_progress`, then after it:
```python
        finalize_progress(args.store, "refresh")
```

- [ ] **Step 5: Add the `running:` line to `status` text output**

In the `status` handler text branch (~after line 227, before `lines.append("phases:")`), insert:

```python
        prog_path = Path(args.store) / ".progress.json"
        if prog_path.exists():
            try:
                pg = json.loads(prog_path.read_text())
            except (OSError, ValueError):
                pg = None
            if pg and not pg.get("done"):
                bits = f"{pg.get('phase')} {pg.get('i')}/{pg.get('n')}"
                if pg.get("pct") is not None:
                    bits += f" ({pg['pct']}%)"
                ago = ""
                try:
                    from datetime import datetime
                    delta = datetime.fromisoformat(_now()) - datetime.fromisoformat(pg["updated"])
                    ago = f", updated {int(delta.total_seconds())}s ago"
                except (ValueError, KeyError, TypeError):
                    pass
                lines.append(f"running: {bits}{ago}")
```

(`Path` and `json` are already imported at the top of `cli.py`.)

- [ ] **Step 6: Run the tests + full suite**

Run: `.venv/bin/pytest tests/test_progress_cli.py -v`
Expected: PASS (3 tests).

Run: `.venv/bin/pytest -q`
Expected: PASS — 448 prior + 16 new (7 progress + 4 runners + 2 refresh + 3 cli) = 464 passing.

- [ ] **Step 7: Commit**

```bash
cd ~/workspace/living-evidence
git add src/living_evidence/tools/schema/cli.py tests/test_progress_cli.py
git commit -m "$(cat <<'EOF'
feat: wire progress into extract/normalize/fidelity/refresh CLI + status

Each long subcommand builds make_emitter, passes on_progress, finalizes after;
--quiet suppresses stderr (heartbeat still written); refresh forwards the
emitter into its sub-runner thunks; status shows a live `running:` line.

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_014XgmvTkQ6UjnQ3ypwFuBtE
EOF
)"
```

---

## Self-Review

**1. Spec coverage:**
- Spec `tools/progress.py` (make_emitter, _noop, finalize_progress, heartbeat schema, recent ring, pct, atomic write, swallow errors) → Task 1. ✓
- Spec runner instrumentation (extract per-study + initial, normalize bucketed + final, fidelity per-study) → Task 2. ✓
- Spec refresh stage frames + forwarding → Task 3 (frames) + Task 4 (CLI forwarding into thunks). ✓
- Spec CLI (`--quiet`, make_emitter, finalize, 4 handlers) → Task 4. ✓
- Spec `status` running line → Task 4 Step 5. ✓
- Spec backward-compat (keyword-only `_noop` default) → Tasks 2-3 signatures + Step 5 regression runs. ✓
- Spec error handling (swallow, atomic, quiet still writes file) → Task 1 impl + `test_emitter_swallows_write_error`, `test_quiet_suppresses_stderr_but_writes_file`. ✓
- Spec out-of-scope (TUI, ETA, state.json persistence, watch subcommand) → not built. ✓

**2. Placeholder scan:** No TBD/TODO/"handle edge cases". Every code step shows full code; loop edits show the exact replacement header + note that the body is unchanged. ✓

**3. Type consistency:** `make_emitter(store_dir, *, quiet=False, now=_utc_now)`, `finalize_progress(store_dir, phase, *, now=_utc_now)`, `on_progress(event: dict)`, event keys `phase/i/n/item/detail`, and `on_progress: Callable = _noop` are identical across Task 1 def, Tasks 2-3 runner params, and Task 4 wiring. Heartbeat keys (`phase/i/n/item/pct/updated/done/recent`) consistent between Task 1 impl, `status` reader (Task 4), and all tests. `total = 1 + len(tail_stages)` and stage numbering (find=1, tail from 2) consistent between Task 3 impl and its test. ✓
