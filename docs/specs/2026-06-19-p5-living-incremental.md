# P5 — Living / Incremental — Design

**Status (2026-06-19):** approved (scope locked with user: **Full P5 minus the scheduler**). Implements the build-spec P5 row: watermark pulls per source, versioned/supersede study nodes on re-extract, re-extraction triggers, and a single `refresh` orchestrator. The launchd/cron scheduler is explicitly **deferred** (user: "skip scheduling now") — `refresh` is run manually.

**Goal:** Make the pipeline *living*: one command pulls only what's new since the last run, re-extracts only studies that actually need it, bumps versions when a study's claims change, and rebuilds every downstream artifact — so re-running is cheap and idempotent.

## Decisions (locked)
1. **Scope = Full P5 − scheduler.** Build watermarks + re-extraction triggers + study versioning + `refresh` orchestrator. No launchd/cron generator this round.
2. Watermark is **per-source**, stored in `state.json`. v1 source = `pubmed` (CT.gov is skipped under the default `rwd` focus).
3. Re-extraction is **triggered**, not unconditional: re-extract a study only when it gained full text, its extraction schema version is stale, or it has no claims — else skip (saves LLM calls). `--force-extract` overrides.
4. Versioning: on a re-extract that **changes** a study's claim set, bump `Study.version` and stamp `Study.extracted_schema_version`. Stale claim files are already pruned by `extract_run`; that prune + the version bump *is* the supersede for same-id re-ingest. (Cross-manifestation supersede via `superseded_by` is unchanged/out of scope.)

## Components

### 1. State: watermarks + schema version (`tools/state/ledger.py`)
- `ProjectState.watermarks: dict[str, str] = {}` — source name → last-pull UTC date (`YYYY-MM-DD`).
- `record_watermark(state, source, date)` — set `watermarks[source]=date`, touch `updated`.
- `SCHEMA_VERSION: int` module constant (current extraction schema generation; bump when the extracted field set changes). Start at `2` (Tier-1+Tier-2 schema shipped).

### 2. Schema: extraction provenance (`tools/schema/models.py`)
- `Study.extracted_schema_version: int | None = None` — the `SCHEMA_VERSION` the study's claims were last extracted under. `None` = never extracted / legacy. Optional → back-compat.

### 3. Incremental PubMed (`tools/sources/pubmed.py`)
- `search_pubmed(query, retmax=50, api_key=None, mindate=None)` and `_esearch_url(..., mindate=None)`: when `mindate` is set, add `mindate=<YYYY/MM/DD>` + `datetype=edat` to the esearch params (Entrez date ≥ mindate). `None` → unchanged (full search). Date format converts `YYYY-MM-DD` → `YYYY/MM/DD`.

### 4. Re-extraction trigger + versioning (`tools/pipeline/extract_run.py`)
- New pure helper `needs_reextract(study, has_fulltext, force=False) -> bool`:
  - `True` if `force`, or study has no claims (`not study.claims`), or `study.extracted_schema_version != SCHEMA_VERSION`, or full text is now available while the prior extraction was abstract-only (`study.provenance.fetched != "full-text"` and `has_fulltext`).
  - else `False` (skip; already current).
- `run_extract(..., force_extract: bool = False)`: before extracting a study, compute `needs_reextract`; if `False`, skip (count as `skipped`). After a successful extract, set `study.extracted_schema_version = SCHEMA_VERSION`; if the new claim-id set differs from the old, `study.version += 1`. Write the study.
- Result dict gains `"skipped"`; ledger `record_extract` already tolerates extra keys (it reads named keys), so add `skipped` to its counts.

### 5. `refresh` orchestrator (`tools/pipeline/refresh.py` + CLI)
- `run_refresh(store_dir, *, find_fn, extract_fn, stages, now, source="pubmed") -> dict` — deterministic glue with **injected stage callables** (testable offline; no network in tests). Each stage is `(name, callable)`; callable returns a result dict or raises. Order: `find → extract → fidelity → normalize → canonicalize → mismatch → dashboard`.
  - Reads `state.watermarks.get(source)`, passes it as the find `mindate` (unless `--full`/`--since` override).
  - Runs each stage in order; a stage that raises is recorded `{"error": ...}` and **stops the chain** for hard-dependency stages (find/extract) but **continues** for independent analysis stages (normalize/canonicalize/mismatch/fidelity/dashboard) — each wrapped, errors collected.
  - On a successful find, `record_watermark(state, source, now_date)`.
  - Returns `{"stages": {name: result_or_error, ...}, "watermark": {...}}`.
- CLI `refresh --store [--config] [--since YYYY-MM-DD] [--full] [--force-extract]`: wires the real stage callables (find with mindate, extract with force flag, fidelity, normalize, canonicalize, mismatch, dashboard) and prints the summary JSON. `--full` ignores the watermark; `--since` overrides it; `--force-extract` re-extracts all.

## Testing
1. `record_watermark` sets the per-source date; `ProjectState.watermarks` round-trips.
2. `_esearch_url(mindate="2026-01-01")` contains `mindate=2026/01/01` + `datetype=edat`; `mindate=None` omits both.
3. `needs_reextract`: no-claims→True; stale schema_version→True; fulltext-now-after-abstract→True; current (claims + current schema + full-text)→False; `force`→True.
4. `run_extract` skips a current study (extractor NOT called) and counts `skipped`; re-extracts on stale schema and bumps `version` when claims change; stamps `extracted_schema_version`.
5. `run_refresh` (with fake stages): runs stages in order, updates watermark from `now`, collects a stage error without aborting the independent tail, returns the summary. A find error stops the chain.
6. CLI `refresh` end-to-end with fakes/empty store: prints summary, records phases, writes dashboard.

## Back-compat
- All new fields optional/defaulted; legacy nodes + state load unchanged (`watermarks` defaults `{}`, `extracted_schema_version` `None`).
- A legacy store (no watermark) → first `refresh` does a full pull then sets the watermark.
- A legacy extracted study (`extracted_schema_version=None`) → `needs_reextract` True on next refresh (re-extracted once to current schema), then stable.

## Future (recorded, not built)
- Scheduler (launchd plist generator / cron) — deferred by user.
- Per-source watermark for CT.gov + other adapters when `--focus all`.
- Content-hash supersede across manifestations; git event-log conventions beyond commit-per-change.
