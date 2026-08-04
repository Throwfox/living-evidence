# Literature-Search Module Merge — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development
> (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use
> checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn `skills/literature-search/` from "SKILL.md prose + one loose script" into one
independent module — a real importable Python core (`lit_search/`) plus two thin interfaces on top
of it: the existing Claude Code skill, and a new local web UI. Fix the dangling-script-path bug
this comparison surfaced along the way.

**Reference:** `docs/specs/2026-08-04-literature-search-module-merge-design.md` — read this first
for the full comparison of the three existing implementations and the *why* behind this structure.
Also supersedes/extends `docs/plans/2026-07-30-literature-search-module.md` (the plan that created
`skills/literature-search/` in the first place — Tasks 0–7 here build on top of what it produced,
not from scratch).

**Scope note:** Milestone A (Tasks 0–7) is unconditional — do this regardless of the still-open
Phase 5–8 scope decision. Milestone B (Task 8) and Milestone C (Task 9) are sketched, not
step-by-step, because they depend on decisions not yet made (full-pipeline scope; web transport
choice) — see the design spec's "Scope options" section. Do not start B or C without confirming
those decisions first.

---

### Task 0: Confirm source materials are unchanged

**Files:** none (read-only verification)

- [ ] **Step 1: Verify the reference scripts this plan ports from still exist**

Run:
```bash
for f in search_database.py; do test -f "references/tte-paper-search/data_source/database/$f" && echo "OK $f"; done
for f in embase_search.py; do test -f "references/tte-paper-search/data_source/embase/$f" && echo "OK $f"; done
for f in scopus_client.py; do test -f "references/tte-paper-search/data_source/scopus/$f" && echo "OK $f"; done
for f in wos_export.py; do test -f "references/tte-paper-search/data_source/wos/$f" && echo "OK $f"; done
for f in config.py download_papers_tte.py extract_related_papers.py score_filter_sort.py; do
  test -f "references/tte-paper-search/scripts/$f" && echo "OK $f"
done
```
Expected: `OK` for all 7 files. If any is missing, stop and re-locate before continuing — later
steps copy these exact paths. (`references/` is gitignored local reference material, not tracked in
this repo — see `.gitignore`.)

---

### Task 1: Fix the dangling-path bug in the 8 ported guides

**Files:**
- Modify: `skills/literature-search/data_source/{database,embase,scopus,wos,paperclip,web}/guide.md`

The comparison found these guides — copied verbatim from `tte-paper-search` — still hardcode
`.claude/skills/tte-paper-search/scripts/...` and `.claude/skills/tte-paper-search/data_source/...`
paths that don't resolve inside this plugin.

- [ ] **Step 1: Find every stale reference**

Run:
```bash
grep -rn "tte-paper-search" skills/literature-search/data_source/*/guide.md
```
Expected: hits in `database/guide.md` (×5: 2 `search_database.py` calls, 2 `score_filter_sort.py`
calls, 1 prose mention), `scopus/guide.md` (×3), `wos/guide.md` (×2), `embase/guide.md` (×4),
`paperclip/guide.md` (×1), `web/guide.md` (×5). Confirm this list matches what's found — if new
references show up (or fewer), re-check against the comparison before proceeding.

- [ ] **Step 2: Replace every `.claude/skills/tte-paper-search/` path with the equivalent path under
  this skill's own tree**

For scripts that will live directly under `scripts/` (after Task 2): rewrite
`.claude/skills/tte-paper-search/scripts/X.py` → `scripts/X.py`. For scripts that stay alongside
their source's guide: rewrite `.claude/skills/tte-paper-search/data_source/<src>/X.py` →
`data_source/<src>/X.py`. Do this per-file (not a blind sed across all guides — the two path shapes
above are not identical, and `web/guide.md` and `database/guide.md` also reference
`score_filter_sort.py`, which is a Phase 5 (scoring) script — see the callout in Step 3 before
touching those two).

- [ ] **Step 3: Decide what to do with the two Phase-5 script references inside `database/guide.md`
  and `web/guide.md`**

These two guides include example invocations of `score_filter_sort.py` even though scoring is
Phase 5 — out of `literature-search`'s current Phase 0–4 scope. Two choices, pick one and apply it
consistently to both files:
  - (a) Keep the reference (rewritten to `scripts/score_filter_sort.py`) as a "downstream example,
    not owned by this skill" — matches how `SKILL.md`'s own "Delegation & layering" section already
    frames Phase 5 as project-specific.
  - (b) Trim those example blocks out of the guide entirely, since this skill's `SKILL.md`
    explicitly says it does not score papers.

Recommended: (a) for now — deleting content is harder to undo than leaving an accurate pointer, and
the guides are read by both this skill and any downstream skill that still does scoring. Revisit if
Milestone B is taken (at that point `score_filter_sort.py`'s logic moves into `lit_search/score.py`
and both guides should point there instead).

- [ ] **Step 4: Verify no stale references remain**

Run:
```bash
grep -rn "tte-paper-search" skills/literature-search/ && echo "STILL STALE" || echo "clean"
```
Expected: `clean`.

- [ ] **Step 5: Commit**

```bash
git add skills/literature-search/data_source
git commit -m "literature-search: fix dangling tte-paper-search script paths in ported guides"
```

---

### Task 2: Port the missing scripts

**Files:**
- Create: `skills/literature-search/scripts/config.py`
- Create: `skills/literature-search/scripts/download_papers_tte.py`
- Create: `skills/literature-search/scripts/score_filter_sort.py`
- Create: `skills/literature-search/data_source/database/search_database.py`
- Create: `skills/literature-search/data_source/embase/embase_search.py`
- Create: `skills/literature-search/data_source/scopus/scopus_client.py`
- Create: `skills/literature-search/data_source/wos/wos_export.py`

- [ ] **Step 1: Copy verbatim**

```bash
cp references/tte-paper-search/scripts/config.py skills/literature-search/scripts/config.py
cp references/tte-paper-search/scripts/download_papers_tte.py skills/literature-search/scripts/download_papers_tte.py
cp references/tte-paper-search/scripts/score_filter_sort.py skills/literature-search/scripts/score_filter_sort.py
cp references/tte-paper-search/data_source/database/search_database.py skills/literature-search/data_source/database/search_database.py
cp references/tte-paper-search/data_source/embase/embase_search.py skills/literature-search/data_source/embase/embase_search.py
cp references/tte-paper-search/data_source/scopus/scopus_client.py skills/literature-search/data_source/scopus/scopus_client.py
cp references/tte-paper-search/data_source/wos/wos_export.py skills/literature-search/data_source/wos/wos_export.py
```

`config.py`'s `UNPAYWALL_EMAIL` is a personal value (currently the user's own email) — leave as-is,
this is a personal plugin, not a distributed one.

- [ ] **Step 2: Smoke-check each script still parses**

```bash
for f in config download_papers_tte score_filter_sort; do
  python3 -m py_compile "skills/literature-search/scripts/$f.py" && echo "OK $f"
done
for src in database embase scopus wos; do
  f=$(ls skills/literature-search/data_source/$src/*.py)
  python3 -m py_compile "$f" && echo "OK $src"
done
```
Expected: `OK` × 7.

- [ ] **Step 3: `extract_related_papers.py` — do not port yet**

This script implements `components.md`'s 80-field extraction schema, which is Milestone B territory
(claim extraction/scoring, not Phase 0–4). Leave it in `references/tte-paper-search/scripts/` for
now; revisit if/when Milestone B is scoped.

- [ ] **Step 4: Commit**

```bash
git add skills/literature-search/scripts skills/literature-search/data_source
git commit -m "literature-search: port missing per-source and scoring scripts from tte-paper-search"
```

---

### Task 3: Scaffold `lit_search/` — the executable core

**Files:**
- Create: `skills/literature-search/lit_search/__init__.py`
- Create: `skills/literature-search/lit_search/state.py`
- Create: `skills/literature-search/lit_search/dedup.py`
- Create: `skills/literature-search/lit_search/openrouter.py`
- Create: `skills/literature-search/lit_search/screen.py`
- Create: `skills/literature-search/lit_search/sources/{pubmed,medline,embase,wos,scopus,paperclip,database,web}.py`

This is the biggest task — it turns the deterministic pieces currently described as prose in
`SKILL.md` (dedup rules, state-file shape, screening routing rules) plus the scripts ported in
Task 2 into one coherent, importable package.

- [ ] **Step 1: `state.py`** — `SearchState` dataclass matching the exact shape documented in
  `SKILL.md`'s "Confirm before persisting" section (`slug, base_folder, current_phase,
  resource_paths, wos_session, embase_config, queries_by_source, queries,
  refined_include_keywords, refined_exclude_keywords, phase_counts, retrieved_by_source`), with
  `load(path)`/`save(path)` and a `screening_results.jsonl` append-only reader/writer that resumes
  by skipping already-seen `paper_id`s (the existing resume behavior, made explicit in code instead
  of prose).

- [ ] **Step 2: `dedup.py`** — implement the cross-source dedup rule from `SKILL.md` exactly:
  primary key PMID (priority order on collision: database > paperclip > pubmed > medline > embase >
  wos > scopus > web), secondary key normalized DOI, tertiary ≥90% fuzzy title match (flagged for
  review, not auto-discarded). Pure function, no I/O — easy to unit test.

- [ ] **Step 3: `openrouter.py`** — promote `scripts/_openrouter_call.py`'s logic into an importable
  function (`complete_json(prompt, api_key, model) -> dict`) instead of a subprocess-only CLI. Keep
  the CLI entry point too (thin wrapper calling the function) so existing Bash-tool invocations from
  `SKILL.md` keep working unchanged during the transition.

- [ ] **Step 4: `screen.py`** — the LLM pre-screen call + broad/narrow routing rules from
  `SKILL.md`'s Phase — Screen section (auto-exclude only on clear off-topic + preprint sources,
  auto-include only on clear on-topic, everything else including `abstract: null` → human review).
  Takes an injected `openrouter.complete_json`-shaped callable so it's testable without a live key
  (mirrors this repo's own "injected fetcher"/`post` convention documented in `CLAUDE.md`).

- [ ] **Step 5: `sources/*.py`** — one function per source, each taking an injectable HTTP
  client/fetcher and returning a list of `{paper_id, title, abstract, source, round}` dicts:
  - `pubmed.py`/`medline.py` — E-utilities `esearch`/`efetch`, ported from the guide's curl
    examples and `tte-search-web`'s `pubmed_search`/`pubmed_fetch` reference implementation
    (§5 of `references/tte-search-web/SKILL.md` has a clean version to start from).
  - `embase.py` — wraps `data_source/embase/embase_search.py`'s REST client.
  - `scopus.py` — wraps `data_source/scopus/scopus_client.py`.
  - `wos.py` — wraps `data_source/wos/wos_export.py` (still requires the `chrome-devtools` MCP
    browser-automation step to happen outside this package — `wos.py` only owns parsing the
    exported RIS/JSON into the common record format, not driving the browser).
  - `paperclip.py`, `database.py`, `web.py` — wrap the existing CLI/script patterns from their
    guides similarly.

- [ ] **Step 6: Verify the package imports cleanly**

```bash
python3 -c "import sys; sys.path.insert(0, 'skills/literature-search'); import lit_search; print('OK')"
```

- [ ] **Step 7: Commit**

```bash
git add skills/literature-search/lit_search
git commit -m "literature-search: extract dedup/state/screen/source-adapter logic into lit_search package"
```

---

### Task 4: `scripts/cli.py` — one stable entry point

**Files:**
- Create: `skills/literature-search/scripts/cli.py`

- [ ] **Step 1: Write a thin argparse CLI over `lit_search/`**

Subcommands: `search --source <s> --query <q> --state <path>`, `dedup --state <path>`,
`screen --state <path> --api-key <key> --model <m>`, mirroring the shape of living-evidence's own
`LE` CLI convention (one entry point, subcommands, `--config`/`--state` flags) so `SKILL.md`'s Bash
invocations read consistently whichever mode/interface is in play.

- [ ] **Step 2: Smoke-check `--help` lists all subcommands**

```bash
python3 skills/literature-search/scripts/cli.py --help
```

- [ ] **Step 3: Commit**

```bash
git add skills/literature-search/scripts/cli.py
git commit -m "literature-search: add cli.py as the single entry point over lit_search"
```

---

### Task 5: Rewrite `SKILL.md`'s Search/Screen sections to call `cli.py`

**Files:**
- Modify: `skills/literature-search/SKILL.md`

- [ ] **Step 1: Replace the prose-described curl/jq pipelines in "Phase — Search" and
  "Phase — Screen" (standalone mode) with `python scripts/cli.py <subcommand> ...` invocations**

Keep everything that must stay LLM-driven as prose (PICO interview, per-source query drafting,
presenting query sets for human review, presenting each paper's PICO-comparison gate) — only the
deterministic steps (execute a source query, cross-source dedup, call the LLM screen and apply
routing rules, persist state) become CLI calls. Structured-backend mode (`LE find`) is untouched.

- [ ] **Step 2: Verify no behavior contract changed**

Re-read the "Output contract" section against the new phase text — `screening_results.jsonl`'s
shape and `search_state.json`'s fields must stay byte-for-byte the same as before this task, since
`tte-paper-search`'s Phase 5 (or whatever eventually reads this skill's output) depends on them
unchanged.

- [ ] **Step 3: Commit**

```bash
git add skills/literature-search/SKILL.md
git commit -m "literature-search: point SKILL.md's Search/Screen phases at lit_search's cli.py"
```

---

### Task 6: Add pytest coverage for the new package

**Files:**
- Create: `skills/literature-search/tests/test_dedup.py`
- Create: `skills/literature-search/tests/test_state.py`
- Create: `skills/literature-search/tests/test_screen.py`
- Create: `skills/literature-search/tests/test_sources.py` (one fake-fetcher test per source)

This is new relative to the original literature-search plan (which had "no new tested Python core"
as an explicit non-goal, because there was no real code yet). Now that `lit_search/` is real code,
give it real tests — same posture as the parent repo's own `tools/` package: network calls go
through an injected client, tests never touch the network.

- [ ] **Step 1: Write the tests** (one behavior per test, injected fakes for HTTP/LLM calls — no
  live network or API key required to run the suite)

- [ ] **Step 2: Run and confirm green**

```bash
cd skills/literature-search && python3 -m pytest -q
```

- [ ] **Step 3: Commit**

```bash
git add skills/literature-search/tests
git commit -m "literature-search: add pytest coverage for lit_search's dedup/state/screen/sources"
```

---

### Task 7: Bump the plugin package

**Files:**
- Modify: `skills/literature-search/SKILL.md` (frontmatter `version:`)
- Modify: `.claude-plugin/plugin.json` (`description`, if scope language changed)

- [ ] **Step 1: Bump `version: 0.1.0` → `0.2.0`** in `SKILL.md` frontmatter — this task set changes
  the skill's internal implementation (prose → package-backed) without changing its documented
  Phase 0–4 scope or output contract.

- [ ] **Step 2: Commit**

```bash
git add skills/literature-search/SKILL.md .claude-plugin/plugin.json
git commit -m "literature-search: bump to 0.2.0 (package-backed core)"
```

---

## Milestone B (deferred — do not start without a scope decision)

**Task 8: Absorb Phases 5–8 (Score, Snowball, Re-search offer, Output) into `lit_search/`.**

Only take this if Option 2 from the design spec's "Scope options" table is chosen. Sketch, not a
step-by-step plan yet:

- Port `components.md`'s 80-field schema and `extract_related_papers.py`'s LLM extraction prompt
  into `lit_search/extract.py`.
- Port `score_filter_sort.py`'s scoring logic into `lit_search/score.py` (already-ported script from
  Task 2 becomes the starting point; wrap its pure functions instead of shelling out).
  `download_papers_tte.py`'s multi-source PDF fetch (Unpaywall → EuropePMC → Sci-Hub fallback) moves
  into `lit_search/download.py` similarly.
  * Note the Sci-Hub fallback path: confirm this is acceptable to keep before porting it verbatim —
    it's already present in the reference implementation, but a fresh design pass is a reasonable
    place to reconsider it rather than carrying it forward silently.
- Snowball (PubMed `elink`/CrossRef reference-chasing) and Output (PubMed verification + PRISMA
  table + `included.md` rendering) become `lit_search/snowball.py` and `lit_search/output.py`.
- Extend `SKILL.md` with Phases 5–8, largely transplanting `tte-paper-search`'s existing phase text
  (it's already well-specified) but pointing at the new package instead of loose scripts.
- Once this ships, `tte-paper-search` (wherever it lives going forward) becomes a thin pointer at
  this module for its entire pipeline, not just Phases 0–4.
- Needs its own test-coverage pass for `score.py`/`extract.py` given the schema's size — scope that
  as part of Task 8, not folded into Task 6 above.

## Milestone C (deferred — confirm transport choice first)

**Task 9: Build `web/` — the thin browser front end.**

Confirm the gate transport (poll+respond vs. blocking-call-in-thread vs. something else — see the
design spec's "Architecture" section) before writing code. Sketch:

- `web/app.py` — minimal server (Flask or FastAPI, either is fine — no SSE requirement) importing
  `lit_search` directly (same process, no subprocess hop).
- One route to start/resume a run (mirrors `SKILL.md`'s Setup phase), one to show current state +
  pending gates, one to submit a gate response.
- Reuses `lit_search/screen.py`'s exact routing rules and `openrouter.py`'s exact call shape — this
  is the point of the merge: the screening design is not reimplemented a third time.
- Depends on Milestone A being complete (needs `lit_search/` to exist); does not depend on
  Milestone B unless the web UI is meant to drive scoring/snowball/output too.
