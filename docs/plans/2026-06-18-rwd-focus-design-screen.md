# RWD-Focus Design-Screen — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Focus the FIND pipeline on real-world-data (RWD) observational studies by default, excluding interventional trials, meta-analyses, and systematic reviews via a named, reversible `focus` toggle — keeping all code.

**Architecture:** Add an `rct` design tier to the classifier; add `FOCUS_PRESETS` + a resolver in `tools/sources/design.py`; resolve the focus at the `find` CLI dispatch (flag overrides `config.json design_screen.focus`; explicit `excluded_tiers` still wins) and skip the ClinicalTrials.gov fetch when the focus is `rwd`. `run_find_digest`'s signature is unchanged.

**Tech Stack:** Python 3, pydantic v2, pytest. Repo `~/workspace/living-evidence`, venv `.venv`, tests `.venv/bin/python -m pytest`. Spec: `docs/specs/2026-06-18-rwd-focus-design-screen.md`. Workflow: solo commits to master.

## Global Constraints

- No code deleted. `--focus all` (or `design_screen.focus: "all"`) restores prior behavior: admits RCTs/synthesis and fetches the CT.gov trial stream.
- `DEFAULT_FOCUS = "rwd"` is the active default (config with no `design_screen` block ⇒ rwd).
- RWD keep-set = observational `primary` only; rwd excludes `{rct, synthesis, case_report, narrative_review, editorial}`.
- Precedence at the CLI: explicit `excluded_tiers` set wins → else named `focus` → else `DEFAULT_FOCUS`. An explicit `excluded_tiers` override is treated as `all`-equivalent for the trial-fetch decision (never silently suppresses trials).
- Classification order: synthesis → rct → case_report → narrative_review → editorial → primary. A meta-analysis/SR of trials stays `synthesis`.
- `study_type` stays a free `str | None`; the new `"rct"` value needs no migration. Legacy stored studies keep their values.
- `run_find_digest(excluded_tiers=None, trials=[...])` behavior unchanged for library callers.

---

### Task 1: `rct` design tier in the classifier

**Files:**
- Modify: `src/living_evidence/tools/sources/design.py`
- Test: `tests/test_design_rct.py` (create)

**Interfaces:**
- Produces: `RCT = "rct"` constant; `classify_design_tier` returns `"rct"` for interventional-trial publications.
- Consumes: existing `classify_design_tier(pub_types, title)`.

- [ ] **Step 1: Write the failing test**

```python
from living_evidence.tools.sources.design import classify_design_tier, RCT, SYNTHESIS, PRIMARY, CASE_REPORT


def test_rct_from_pubtype():
    assert classify_design_tier(["Randomized Controlled Trial", "Journal Article"], "A drug trial") == RCT
    assert classify_design_tier(["Clinical Trial, Phase III"], "Phase 3 study") == RCT
    assert classify_design_tier(["Pragmatic Clinical Trial"], "Pragmatic trial") == RCT


def test_rct_from_title_when_untagged():
    assert classify_design_tier(["Journal Article"], "A randomized controlled trial of semaglutide") == RCT
    assert classify_design_tier([], "Liraglutide vs placebo: a placebo-controlled trial") == RCT


def test_meta_analysis_of_rcts_stays_synthesis():
    # synthesis is detected before rct: an SR/MA of trials is not an rct
    assert classify_design_tier(["Meta-Analysis"], "Systematic review and meta-analysis of GLP-1 RA trials") == SYNTHESIS


def test_observational_stays_primary():
    assert classify_design_tier(["Journal Article"], "Cohort study of GLP-1 RA users in a claims database") == PRIMARY
    assert classify_design_tier(["Observational Study"], "Retrospective cohort") == PRIMARY


def test_case_report_unchanged():
    assert classify_design_tier(["Case Reports"], "A case of thyroid cancer") == CASE_REPORT
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_design_rct.py -v`
Expected: FAIL (`ImportError: cannot import name 'RCT'`).

- [ ] **Step 3: Add the RCT tier**

In `src/living_evidence/tools/sources/design.py`, add the constant beside the others (after `EDITORIAL = "editorial"`):

```python
RCT = "rct"
```

Add the pub-type set + title regex beside `_SYNTHESIS_PT` / `_EDITORIAL_PT`:

```python
_RCT_PT = {
    "randomized controlled trial",
    "controlled clinical trial",
    "clinical trial",
    "clinical trial, phase i", "clinical trial, phase ii",
    "clinical trial, phase iii", "clinical trial, phase iv",
    "pragmatic clinical trial", "adaptive clinical trial",
    "equivalence trial",
}
_RCT_TITLE_RE = re.compile(
    r"\brandomi[sz]ed controlled trial\b|\brandomi[sz]ed\b.*\btrial\b|"
    r"\bplacebo[-\s]controlled\b.*\btrial\b|\bRCT\b", re.I)
```

In `classify_design_tier`, insert the rct check **after** the synthesis block and **before** the case-report block:

```python
    if pts & _SYNTHESIS_PT or _SYNTHESIS_TITLE_RE.search(title):
        return SYNTHESIS
    if pts & _RCT_PT or _RCT_TITLE_RE.search(title):
        return RCT
    if "case reports" in pts or _CASE_TITLE_RE.search(title):
        return CASE_REPORT
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_design_rct.py -v`
Expected: PASS (5 passed).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/sources/design.py tests/test_design_rct.py
git commit -m "feat(design): rct study-type tier (interventional-trial publications)"
```

---

### Task 2: Focus presets + resolvers

**Files:**
- Modify: `src/living_evidence/tools/sources/design.py`
- Test: `tests/test_design_focus.py` (create)

**Interfaces:**
- Consumes: `RCT`/`SYNTHESIS`/`CASE_REPORT`/`NARRATIVE_REVIEW`/`EDITORIAL` (Task 1 + existing).
- Produces:
  - `FOCUS_PRESETS: dict[str, frozenset[str]]` with keys `"rwd"`, `"all"`.
  - `DEFAULT_FOCUS = "rwd"`.
  - `resolve_excluded_tiers(focus: str | None = None, explicit: set[str] | None = None) -> set[str]`.
  - `resolve_focus_name(focus: str | None = None, explicit: set[str] | None = None) -> str` — the effective focus name; `"all"` whenever `explicit` is set, else the given focus or `DEFAULT_FOCUS`.

- [ ] **Step 1: Write the failing test**

```python
from living_evidence.tools.sources.design import (
    FOCUS_PRESETS, DEFAULT_FOCUS, resolve_excluded_tiers, resolve_focus_name,
    RCT, SYNTHESIS, CASE_REPORT, NARRATIVE_REVIEW, EDITORIAL,
)


def test_presets():
    assert DEFAULT_FOCUS == "rwd"
    assert FOCUS_PRESETS["rwd"] == frozenset({RCT, SYNTHESIS, CASE_REPORT, NARRATIVE_REVIEW, EDITORIAL})
    assert FOCUS_PRESETS["all"] == frozenset({NARRATIVE_REVIEW, EDITORIAL})


def test_resolve_excluded_tiers_precedence():
    # explicit wins
    assert resolve_excluded_tiers("rwd", {"editorial"}) == {"editorial"}
    # named focus
    assert resolve_excluded_tiers("all", None) == {NARRATIVE_REVIEW, EDITORIAL}
    assert resolve_excluded_tiers("rwd", None) == {RCT, SYNTHESIS, CASE_REPORT, NARRATIVE_REVIEW, EDITORIAL}
    # None -> default rwd
    assert resolve_excluded_tiers(None, None) == FOCUS_PRESETS["rwd"]
    # unknown focus -> default rwd (never crash)
    assert resolve_excluded_tiers("bogus", None) == FOCUS_PRESETS["rwd"]


def test_resolve_focus_name():
    assert resolve_focus_name(None, None) == "rwd"
    assert resolve_focus_name("all", None) == "all"
    assert resolve_focus_name("rwd", None) == "rwd"
    # explicit override -> treated as 'all' for the trial-fetch decision
    assert resolve_focus_name("rwd", {"editorial"}) == "all"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_design_focus.py -v`
Expected: FAIL (ImportError on `FOCUS_PRESETS`).

- [ ] **Step 3: Implement presets + resolvers**

In `design.py`, after the `DEFAULT_EXCLUDED_TIERS` line, add:

```python
# A "focus" is a named preset that expands to a set of excluded design tiers.
# "all" reproduces the prior default (only junk excluded); "rwd" keeps
# observational `primary` only. Add presets here as the corpus grows.
FOCUS_PRESETS = {
    "rwd": frozenset({RCT, SYNTHESIS, CASE_REPORT, NARRATIVE_REVIEW, EDITORIAL}),
    "all": frozenset({NARRATIVE_REVIEW, EDITORIAL}),
}
DEFAULT_FOCUS = "rwd"


def resolve_excluded_tiers(focus: str | None = None,
                           explicit: "set[str] | None" = None) -> "set[str]":
    """Resolve which design tiers to screen OUT before the relevance judge.

    Precedence: an explicit excluded_tiers set wins (full manual control);
    else the named focus preset; else DEFAULT_FOCUS. An unknown focus name
    falls back to DEFAULT_FOCUS so the pipeline never crashes on a typo.
    """
    if explicit is not None:
        return set(explicit)
    if focus is None:
        focus = DEFAULT_FOCUS
    return set(FOCUS_PRESETS.get(focus, FOCUS_PRESETS[DEFAULT_FOCUS]))


def resolve_focus_name(focus: str | None = None,
                       explicit: "set[str] | None" = None) -> str:
    """Effective focus NAME, used to decide whether to fetch the CT.gov trial
    stream. An explicit excluded_tiers override is treated as 'all' so a manual
    tier override never silently suppresses trials; otherwise the given focus
    or DEFAULT_FOCUS."""
    if explicit is not None:
        return "all"
    return focus or DEFAULT_FOCUS
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_design_focus.py -v`
Expected: PASS (3 passed).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/sources/design.py tests/test_design_focus.py
git commit -m "feat(design): focus presets + resolve_excluded_tiers/resolve_focus_name (default rwd)"
```

---

### Task 3: Wire focus into the `find` CLI + skip CT.gov under rwd

**Files:**
- Modify: `src/living_evidence/tools/schema/cli.py`
- Test: `tests/test_cli_find_focus.py` (create)

**Interfaces:**
- Consumes: `resolve_excluded_tiers`, `resolve_focus_name` (Task 2); existing `find` subparser + dispatch; `pubmed.search_pubmed`, `clinicaltrials.search_clinicaltrials`, `run_find_digest`.
- Produces: `find --focus {rwd,all}` flag; reads `config.json design_screen.focus`; passes the resolved `excluded_tiers` to `run_find_digest`; skips the CT.gov fetch (passes `trials=[]`) when `resolve_focus_name(...) == "rwd"`.

**IMPORTANT for the implementer:** Open `src/living_evidence/tools/schema/cli.py` and read the existing `find` subparser definition and its dispatch block (around the `design_screen`/`excluded_tiers` parse and the `search_pubmed` / `search_clinicaltrials` calls). Match the real variable names (`cfg`, `args`, `records`, `trials`, the `run_find_digest(...)` call and its keyword for excluded tiers) verbatim. The code below is the shape to integrate, not literal line numbers.

- [ ] **Step 1: Write the failing test**

The pipeline calls are network-bound, so test the resolution + trial-skip decision by monkeypatching the two search adapters and `run_find_digest`, then asserting what the dispatch passed. Adjust the import path of the dispatch entry point to the real one (the module is `living_evidence.tools.schema.cli`; the test calls its `main`/argv entry — match how other CLI tests in `tests/` invoke it; read one first, e.g. `tests/test_cli*.py`).

```python
import json
from pathlib import Path
import living_evidence.tools.schema.cli as cli
from living_evidence.tools.sources.design import RCT, SYNTHESIS


def _seed_store(tmp_path):
    store = tmp_path / "store"; store.mkdir()
    # minimal state.json so the find dispatch runs; mirror how other CLI tests seed it
    (store / "state.json").write_text(json.dumps({
        "store_id": "s", "query": "glp1", "protocol": None,
        "phases": {}, "lineage": [], "decisions": [], "updated": "2026-06-18T00:00:00+00:00"
    }), encoding="utf-8")
    return store


def test_focus_rwd_skips_trials_and_excludes_rct(tmp_path, monkeypatch):
    store = _seed_store(tmp_path)
    captured = {}
    monkeypatch.setattr(cli.pubmed, "search_pubmed", lambda *a, **k: [])
    def _ct(*a, **k):
        captured["ct_called"] = True
        return []
    monkeypatch.setattr(cli.clinicaltrials, "search_clinicaltrials", _ct)
    def _fake_digest(records, trials, *a, **k):
        captured["excluded_tiers"] = set(k.get("excluded_tiers") or (a[0] if a else set()))
        captured["trials"] = trials
        return {"accepted": 0, "queued": 0, "rejected": 0, "total": 0, "trials": 0}
    monkeypatch.setattr(cli, "run_find_digest", _fake_digest)

    cli.main(["find", "glp1", "--store", str(store), "--config", "/nonexistent.json", "--focus", "rwd"])

    assert RCT in captured["excluded_tiers"] and SYNTHESIS in captured["excluded_tiers"]
    assert captured["trials"] == []                 # CT.gov skipped under rwd
    assert captured.get("ct_called") is not True


def test_focus_all_fetches_trials(tmp_path, monkeypatch):
    store = _seed_store(tmp_path)
    captured = {}
    monkeypatch.setattr(cli.pubmed, "search_pubmed", lambda *a, **k: [])
    monkeypatch.setattr(cli.clinicaltrials, "search_clinicaltrials",
                        lambda *a, **k: (captured.__setitem__("ct_called", True) or []))
    monkeypatch.setattr(cli, "run_find_digest",
                        lambda records, trials, *a, **k: {"accepted": 0, "queued": 0, "rejected": 0, "total": 0, "trials": 0})
    cli.main(["find", "glp1", "--store", str(store), "--config", "/nonexistent.json", "--focus", "all"])
    assert captured.get("ct_called") is True
```

> If the dispatch references `cli.run_find_digest` via a different import binding (e.g. `from ...pipeline.find_digest import run_find_digest`), monkeypatch the name as it is bound IN `cli` (that is why the test patches `cli.run_find_digest`). Likewise `cli.pubmed` / `cli.clinicaltrials` must be the module references the dispatch actually calls — confirm by reading the imports at the top of `cli.py` and adjust the patch targets to match. If the entry point is not `cli.main(argv)`, match the real one used by sibling CLI tests.

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_cli_find_focus.py -v`
Expected: FAIL (`--focus` not a recognized argument, or trials still fetched under rwd).

- [ ] **Step 3: Add the flag + resolution + trial-skip**

Add to the `find` subparser (beside its other arguments):

```python
    p_find.add_argument("--focus", choices=["rwd", "all"], default=None,
                        help="design focus preset (default: config design_screen.focus, else rwd)")
```

In the `find` dispatch, replace the current excluded-tiers parse with the resolver and gate the CT.gov fetch. Integrate using the real local names:

```python
    from living_evidence.tools.sources.design import resolve_excluded_tiers, resolve_focus_name
    ds = cfg.get("design_screen", {})
    explicit = set(ds["excluded_tiers"]) if "excluded_tiers" in ds else None
    focus = args.focus or ds.get("focus")
    excluded_tiers = resolve_excluded_tiers(focus, explicit)
    fetch_trials = resolve_focus_name(focus, explicit) != "rwd"

    records = pubmed.search_pubmed(args.query, retmax=args.retmax, api_key=api_key)
    trials = clinicaltrials.search_clinicaltrials(args.query, page_size=args.retmax) if fetch_trials else []
    # ... existing run_find_digest(...) call, now passing excluded_tiers=excluded_tiers and trials=trials
```

Ensure the `run_find_digest(...)` call passes `excluded_tiers=excluded_tiers` (it previously passed the parsed set or None) and `trials=trials`. Keep every other argument of that call unchanged.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_cli_find_focus.py -v`
Expected: PASS (2 passed). Also run `.venv/bin/python -m living_evidence.tools.schema.cli find --help` and confirm `--focus` appears.

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/schema/cli.py tests/test_cli_find_focus.py
git commit -m "feat(cli): find --focus + design_screen.focus; skip CT.gov trials under rwd"
```

---

### Task 4: Pipeline screen test + skill docs + full-suite/back-compat gate

**Files:**
- Test: `tests/test_find_digest_rwd.py` (create)
- Modify: `/Users/bianjiang/Library/Mobile Documents/iCloud~md~obsidian/Documents/ji0ng.bi0n/.claude/skills/living-evidence/SKILL.md`

**Interfaces:**
- Consumes: `run_find_digest` (existing), `resolve_excluded_tiers` (Task 2), `classify_design_tier`/`RCT` (Task 1).

- [ ] **Step 1: Write the pipeline screen test**

Prove an `rct` study is screened OUT by the rwd excluded set while an observational `primary` survives. Read the existing `tests/` for how `run_find_digest` is exercised with fake records/judge (there is prior coverage of the design screen — mirror its fixtures: `SourceRecord` construction, a `FakeJudge`, and the `run_find_digest(records, trials, ..., excluded_tiers=...)` call). Then:

```python
from living_evidence.tools.sources.design import resolve_excluded_tiers, RCT
# ... import SourceRecord, run_find_digest, FakeJudge (or judge=None) and any required dirs the same way the existing design-screen test does.


def test_rwd_excludes_rct_keeps_observational(tmp_path):
    excluded = resolve_excluded_tiers("rwd", None)
    # Build two SourceRecords: one with pub_types ["Randomized Controlled Trial"]
    # (classifies -> rct), one observational cohort (-> primary). Run
    # run_find_digest with excluded_tiers=excluded and trials=[].
    # Assert: the rct study lands in _rejected/ with reason containing "rct";
    # the observational study is NOT rejected for design (passes to judge/gate).
    ...
```

Fill the body using the EXACT fixture pattern from the existing design-screen test (record fields, output dirs, return-dict keys). The assertion contract: rct → rejected with `reason` containing `"rct"`; observational primary → not design-rejected.

- [ ] **Step 2: Run it**

Run: `.venv/bin/python -m pytest tests/test_find_digest_rwd.py -v`
Expected: PASS. If the rct study is not rejected, the screen is not honoring the resolved set — STOP and report (do not loosen the assertion).

- [ ] **Step 3: Update the `/living-evidence` skill docs**

In `.claude/skills/living-evidence/SKILL.md`, in the Phase 1 (Find + Screen) section, add a short note:

> **Design focus (default RWD).** FIND screens to real-world-data observational studies by default (`--focus rwd`): interventional trials (RCTs), meta-analyses, and systematic reviews are excluded before judging, and the ClinicalTrials.gov trial stream is not fetched. Tell the user this at the start of FIND. To widen, pass `--focus all` (or set `design_screen.focus: "all"` in config.json) — that re-admits RCTs/synthesis and fetches trials. An explicit `design_screen.excluded_tiers` list overrides the preset entirely.

And update the Phase 1 `find` command example to include `--focus rwd`:

```bash
LE find "<query>" --store "$STORE" --config "$CFG" --retmax 25 --focus rwd
```

- [ ] **Step 4: Back-compat test (config without design_screen ⇒ rwd)**

Add to `tests/test_design_focus.py` (or the cli test) a check that a missing/empty `design_screen` block resolves to the rwd preset:

```python
def test_missing_design_screen_defaults_rwd():
    from living_evidence.tools.sources.design import resolve_excluded_tiers, FOCUS_PRESETS
    ds = {}  # config.json with no design_screen
    explicit = set(ds["excluded_tiers"]) if "excluded_tiers" in ds else None
    focus = None or ds.get("focus")
    assert resolve_excluded_tiers(focus, explicit) == FOCUS_PRESETS["rwd"]
```

- [ ] **Step 5: Run the FULL suite**

Run: `.venv/bin/python -m pytest -q`
Expected: PASS — prior tests + the new ones, zero failures. If a prior test asserted the OLD default-exclusion behavior at the CLI (only narrative/editorial) it will now see rwd — fix that test to pass `--focus all` or `design_screen.focus: "all"` for its scenario, and note exactly which test + the change in your report. Do NOT loosen any assertion beyond switching it to the explicit focus it intends.

- [ ] **Step 6: Commit**

```bash
git add tests/test_find_digest_rwd.py tests/test_design_focus.py
git commit -m "test(find): rwd screen excludes rct; back-compat default; pipeline screen test"
# SKILL.md is a vault file (separate, not in this git repo) — no add needed; note it in the report.
```

---

## Self-Review

**1. Spec coverage:**
- §Design.1 rct tier → Task 1. ✓
- §Design.2 presets + resolve_excluded_tiers + resolve_focus_name → Task 2. ✓
- §Design.3 CLI flag + config focus + skip trials under rwd + precedence → Task 3. ✓
- §Design.4 skill docs → Task 4 Step 3. ✓
- §Design.5 extraction touch-point (no new work) → noted, no task needed. ✓
- §Testing items 1-6 → Tasks 1-4 tests. ✓
- §Back-compat → Task 4 Steps 4-5. ✓

**2. Placeholder scan:** Task 3 and Task 4 Step 1 carry "read the existing test/dispatch and match the real names" instructions — necessary because the exact CLI entry point, the `run_find_digest` keyword, and the existing design-screen fixture are environment-specific; the tested CONTRACT (excluded set contains rct/synthesis, trials empty under rwd, rct rejected) is fully specified. Acceptable per the same pattern used in prior plans.

**3. Type consistency:** `resolve_excluded_tiers(focus, explicit) -> set[str]`, `resolve_focus_name(focus, explicit) -> str`, `FOCUS_PRESETS` keys `"rwd"`/`"all"`, `RCT="rct"`, classification order synthesis→rct→case_report→… are consistent across Tasks 1-4 and the spec.

## Execution Handoff

After saving, offer Subagent-Driven (recommended) vs Inline execution.
