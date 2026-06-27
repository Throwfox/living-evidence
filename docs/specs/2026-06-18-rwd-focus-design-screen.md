# Real-World-Data Focus + Design-Screen Presets — Design

**Status:** approved (decisions locked 2026-06-18).

**Goal:** Make the living-evidence FIND pipeline focus on real-world-data (RWD) observational studies by default, excluding interventional trials, meta-analyses, and systematic reviews from the initial search — via a named, reversible toggle. No code is deleted; switching the focus to `all` (or a future preset) re-enables the excluded designs and the ClinicalTrials.gov surveillance stream.

**Non-goal:** This does not build new analysis for trials/synthesis; it only gates what the initial search admits. Re-enabling those designs for actual ingestion/analysis is future roadmap.

## Motivation

Today the design-tier screen (`tools/sources/design.py` + `tools/pipeline/find_digest.py`) classifies each study into `{primary, synthesis, case_report, narrative_review, editorial}` and drops `excluded_tiers` (default `{narrative_review, editorial}`) before the relevance judge. Two gaps block an RWD focus:

1. **No RCT tier.** Randomized/clinical-trial *publications* are classified `primary` — the same bucket as observational RWD (cohort/case-control/registry). So excluding `synthesis`/`case_report` still admits interventional trials. RWD focus requires separating RCTs.
2. **No focus toggle.** `excluded_tiers` is a flat config list with no named presets; there is no single switch to say "RWD only now, everything later," and the ClinicalTrials.gov fetch always runs.

## Decisions (locked)

1. **Add an `rct` study_type** to the classifier (interventional-trial publications).
2. **RWD keep-set = observational `primary` only.** RWD focus excludes `{rct, synthesis, case_report, narrative_review, editorial}`.
3. **RWD is the active default,** exposed via named presets; CT.gov trials are skipped under `rwd`; `all` restores prior behavior. Code is kept, not deleted.

## Design

### 1. Classifier: new `rct` tier (`tools/sources/design.py`)

Add constant `RCT = "rct"`. Detect interventional-trial publications from PubMed publication types and a title backstop, inserted **after** the synthesis check (a systematic review / meta-analysis *of* trials stays `synthesis`) and **before** `case_report`:

```python
RCT = "rct"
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
    r"\brandomi[sz]ed\b.*\btrial\b|\brandomi[sz]ed controlled trial\b|\bRCT\b|"
    r"\bplacebo[-\s]controlled\b.*\btrial\b", re.I)
```

Classification order becomes: synthesis → **rct** → case_report → narrative_review → editorial → primary. (`primary` now means non-interventional original research = the RWD bucket.)

Rationale for ordering: synthesis first (an SR/MA is never reclassified as a trial); rct before case_report (a single-arm phase trial reported as a "case" is still a trial); everything an interventional pub_type does not cover falls through to `primary`.

### 2. Focus presets + resolver (`tools/sources/design.py`)

```python
# A "focus" is a named preset that expands to a set of excluded design tiers.
FOCUS_PRESETS = {
    "rwd": frozenset({RCT, SYNTHESIS, CASE_REPORT, NARRATIVE_REVIEW, EDITORIAL}),
    "all": frozenset({NARRATIVE_REVIEW, EDITORIAL}),   # prior default behavior
}
DEFAULT_FOCUS = "rwd"

def resolve_excluded_tiers(focus: str | None = None,
                           explicit: set[str] | None = None) -> set[str]:
    """Resolve the design tiers to screen OUT.

    Precedence: an explicit `excluded_tiers` set wins (full manual control);
    else the named `focus` preset; else the DEFAULT_FOCUS preset. An unknown
    focus name falls back to DEFAULT_FOCUS (never crashes the pipeline).
    """
    if explicit is not None:
        return set(explicit)
    if focus is None:
        focus = DEFAULT_FOCUS
    return set(FOCUS_PRESETS.get(focus, FOCUS_PRESETS[DEFAULT_FOCUS]))
```

`DEFAULT_EXCLUDED_TIERS` is retained for back-compat but is no longer the default path (it equals `FOCUS_PRESETS["all"]`).

### 3. Wire focus into FIND (`tools/schema/cli.py`)

The `find` dispatch resolves the focus and decides whether to fetch trials:

- New CLI flag `find --focus {rwd,all}` (default unset → falls to config/preset).
- `config.json` block: `design_screen.focus` (string) and the existing `design_screen.excluded_tiers` (explicit override, still honored).
- Resolution in the dispatch:
  ```python
  ds = cfg.get("design_screen", {})
  focus = args.focus or ds.get("focus")        # CLI overrides config
  explicit = set(ds["excluded_tiers"]) if "excluded_tiers" in ds else None
  excluded_tiers = resolve_excluded_tiers(focus, explicit)
  fetch_trials = (resolve_focus_name(focus, explicit) != "rwd")
  ```
- **Skip the ClinicalTrials.gov fetch when the focus is `rwd`** (the trial surveillance stream is part of the initial search the user wants excluded). When skipped, `trials = []` is passed to `run_find_digest` (which already accepts a trials list); under `all`, the CT.gov adapter runs as today. A small helper `resolve_focus_name(focus, explicit) -> str` returns the effective focus name (`"rwd"` when defaulting, the explicit name otherwise; `"all"` whenever an explicit `excluded_tiers` is set so a manual override never silently suppresses trials).

`run_find_digest`'s signature is unchanged — it still takes `excluded_tiers` and `trials`; all new logic lives at the CLI resolution layer. `excluded_tiers=None` continues to fall back to `DEFAULT_EXCLUDED_TIERS` inside `find_digest` for any non-CLI caller, but the CLI always passes a resolved set.

### 4. `/living-evidence` skill (vault `.claude/skills/living-evidence/SKILL.md`)

Phase 0/1 documents the focus:
- Default focus = `rwd`; the skill states this to the user at the start of FIND ("screening to real-world-data observational studies; trials, meta-analyses, and systematic reviews are off for now — say 'include trials' to switch to `all`").
- Phase 1 `find` call passes `--focus rwd` explicitly (or relies on config default).
- Document that `--focus all` (or `design_screen.focus: "all"`) re-enables RCTs, synthesis, and the CT.gov trial stream.

### 5. Extraction touch-point (no new work now)

`extract/claims.py::_rob_tool` already branches on `"rct"` (RoB 2) — adding the tier makes that branch reachable, which is correct. Under the `rwd` default no RCTs are admitted, so the RCT-specific *extractor prompt* is **future roadmap** (a paper screened in under `all` would currently fall to the `primary` extractor prompt — acceptable, noted).

## Data flow (after)

```
query → PubMed records (+pub_types)         [CT.gov fetched ONLY if focus != rwd]
      → dedup → classify_design_tier → study_type ∈ {primary, rct, synthesis, case_report, narrative_review, editorial}
      → design screen: drop study_type ∈ resolve_excluded_tiers(focus, explicit)   [rwd ⇒ {rct,synthesis,case_report,narrative_review,editorial}]
      → relevance judge (survivors only) → gate → studies/
```

## Back-compat

- All schema unchanged; `study_type` is a free `str | None`, so the new `"rct"` value needs no migration and legacy stored studies (classified before this change) keep their values until re-found.
- A `config.json` with **no** `design_screen` block now defaults to `focus="rwd"` (the intended active default). A config that sets `design_screen.excluded_tiers` explicitly keeps full manual control and does **not** skip trials (treated as `all`-equivalent for the trial-fetch decision).
- `run_find_digest(excluded_tiers=None, trials=[...])` behavior is unchanged for library callers.

## Testing

1. `classify_design_tier`: RCT pub_types → `rct`; RCT title backstop (untagged) → `rct`; meta-analysis-of-RCTs → `synthesis` (not rct); observational cohort → `primary`; existing cases unchanged.
2. `resolve_excluded_tiers`: `rwd` preset set; `all` preset set; `None` → rwd; unknown focus → rwd; explicit override wins.
3. `resolve_focus_name` / trial-fetch decision: rwd ⇒ skip; all ⇒ fetch; explicit excluded_tiers ⇒ fetch.
4. find pipeline: with focus=rwd an RCT study is rejected with reason `excluded by design type: rct`; an observational primary survives to the judge; trials list is empty.
5. CLI: `find --focus all` admits rct/synthesis and fetches trials; `--focus` overrides config; config `focus` honored when no flag.
6. Back-compat: config without `design_screen` ⇒ rwd; config with explicit `excluded_tiers` ⇒ that set + trials fetched.

## Future roadmap (code kept, off by default)

- RCT-specific extractor prompt + RoB 2 extraction path.
- Synthesis (meta-analysis / systematic review) ingestion + AMSTAR 2.
- ClinicalTrials.gov trial surveillance as a first-class watched stream.
- Additional focus presets (e.g. `trials`, `synthesis`, `cohort-only`) as the corpus expands.
