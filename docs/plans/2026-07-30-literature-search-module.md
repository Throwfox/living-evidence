# Literature-Search Shared Module Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Extract living-evidence's Phase 0 (Intent) + Phase 1 (Find+Screen) and tte-skills'
`tte-paper-search` Phases 0–4 into one reusable, prompt-driven skill (`literature-search`),
packaged as a personal Claude Code plugin, with living-evidence and tte-skills each pointing at it
instead of duplicating the logic.

**Architecture:** A new skill at `living-evidence/skills/literature-search/` with two
auto-detected modes — structured-backend (shells living-evidence's tested `LE` CLI when present)
and standalone (owns its own `search_state.json`, ported from `tte-paper-search`). Per-source query
guides are copied over from `tte-paper-search/data_source/*` unmodified. living-evidence's own
skill and tte-skills' `tte-paper-search` skill are then trimmed to delegate to it. Packaged as a
plugin via `.claude-plugin/plugin.json` + a local marketplace manifest.

**Tech Stack:** Markdown skill files (Claude Code SKILL.md convention), one small stdlib-only
Python helper script (OpenRouter HTTP call), Claude Code plugin/marketplace JSON manifests.

**Reference:** `docs/specs/2026-07-30-literature-search-module-design.md` (design spec —
read this first for the *why*; this plan is the *how*).

---

### Task 0: Confirm source materials are unchanged

**Files:** none (read-only verification)

- [ ] **Step 1: Verify the source SKILL.md files this plan quotes/ports from haven't moved**

Run:
```bash
test -f "f:/github/tte-skills/.claude/skills/tte-paper-search/SKILL.md" && \
test -f "f:/github/living-evidence/skills/living-evidence/SKILL.md" && \
test -f "f:/github/tte-skills/reference/lit-extract/_openrouter_call.py" && \
echo OK
```
Expected: `OK`. If any path is missing, stop and re-locate it before continuing — later steps
`cp`/reference these exact paths.

---

### Task 1: Scaffold the `literature-search` skill directory + port source guides

**Files:**
- Create: `living-evidence/skills/literature-search/data_source/pubmed/guide.md`
- Create: `living-evidence/skills/literature-search/data_source/medline/guide.md`
- Create: `living-evidence/skills/literature-search/data_source/embase/guide.md`
- Create: `living-evidence/skills/literature-search/data_source/wos/guide.md`
- Create: `living-evidence/skills/literature-search/data_source/scopus/guide.md`
- Create: `living-evidence/skills/literature-search/data_source/paperclip/guide.md`
- Create: `living-evidence/skills/literature-search/data_source/database/guide.md`
- Create: `living-evidence/skills/literature-search/data_source/web/guide.md`
- Create: `living-evidence/skills/literature-search/paperclip.md`

These guides are source-specific query syntax/fetch mechanics (not PICOS- or TTE-specific), so
they port verbatim — no content edits.

- [ ] **Step 1: Create the directory tree and copy the 8 guides + paperclip.md verbatim**

Run:
```bash
mkdir -p "f:/github/living-evidence/skills/literature-search/data_source"
for src in pubmed medline embase wos scopus paperclip database web; do
  mkdir -p "f:/github/living-evidence/skills/literature-search/data_source/$src"
  cp "f:/github/tte-skills/.claude/skills/tte-paper-search/data_source/$src/guide.md" \
     "f:/github/living-evidence/skills/literature-search/data_source/$src/guide.md"
done
cp "f:/github/tte-skills/.claude/skills/tte-paper-search/paperclip.md" \
   "f:/github/living-evidence/skills/literature-search/paperclip.md"
```

- [ ] **Step 2: Verify all 9 files copied**

Run:
```bash
find "f:/github/living-evidence/skills/literature-search" -name "*.md" | sort
```
Expected: 9 paths — `paperclip.md` plus one `data_source/<source>/guide.md` for each of pubmed,
medline, embase, wos, scopus, paperclip, database, web.

- [ ] **Step 3: Commit**

```bash
cd "f:/github/living-evidence"
git add skills/literature-search/data_source skills/literature-search/paperclip.md
git commit -m "literature-search: port multi-source query guides from tte-paper-search"
```

---

### Task 2: Port the standalone-mode OpenRouter helper script

**Files:**
- Create: `living-evidence/skills/literature-search/scripts/_openrouter_call.py`

- [ ] **Step 1: Copy the helper and rename its referer tag**

Run:
```bash
mkdir -p "f:/github/living-evidence/skills/literature-search/scripts"
cp "f:/github/tte-skills/reference/lit-extract/_openrouter_call.py" \
   "f:/github/living-evidence/skills/literature-search/scripts/_openrouter_call.py"
```

Then edit `living-evidence/skills/literature-search/scripts/_openrouter_call.py`: change the
`"HTTP-Referer": "lit-extract-skill",` line (inside the `headers=` dict passed to
`urllib.request.Request`) to:

```python
            "HTTP-Referer": "literature-search-skill",
```

- [ ] **Step 2: Smoke-check the script is syntactically valid and the flag stayed the same**

Run:
```bash
python3 -m py_compile "f:/github/living-evidence/skills/literature-search/scripts/_openrouter_call.py" && echo OK
python3 "f:/github/living-evidence/skills/literature-search/scripts/_openrouter_call.py" --help
```
Expected: `OK`, then argparse usage listing `--model`, `--prompt-file`, `--output-file`,
`--api-key`.

- [ ] **Step 3: Commit**

```bash
cd "f:/github/living-evidence"
git add skills/literature-search/scripts/_openrouter_call.py
git commit -m "literature-search: port OpenRouter call helper for standalone-mode screening"
```

---

### Task 3: Write `literature-search/SKILL.md`

**Files:**
- Create: `living-evidence/skills/literature-search/SKILL.md`

This is the core deliverable: the phase-gated orchestrator with backend auto-detection. Write the
exact content below.

- [ ] **Step 1: Write the file**

```markdown
---
name: literature-search
description: Turn a research question into a screened literature corpus — PICOS/PICO intent, multi-source search (PubMed, MEDLINE, Embase, Web of Science, Scopus, Paperclip, CSV/database import, web fallback), dedup, and LLM relevance screening. Auto-detects whether the host project has a tested screening backend (living-evidence's `LE` CLI with a citation gate + dual-reviewer judge) and delegates to it when present, else runs a standalone prompt-driven pipeline. Trigger on "search for papers", "screen literature", "find studies on", "systematic review search", "/literature-search", or when a downstream skill needs a screened corpus of papers.
version: 0.1.0
created: 2026-07-30
---

# Literature Search — Intent + Multi-Source Find + Screen

## Overview

This skill turns a vague research question into a **screened literature corpus**: a PICOS/PICO
protocol, a set of source queries, and a set of papers sorted into accepted / rejected / needs-review.
It does not extract claims, score papers against a target, chase snowball references, or write
final output tables — those are downstream, project-specific concerns that consume this skill's
output.

It runs in one of two modes, decided once at Setup and never mixed within a run:

- **Structured-backend mode** — the host project has a tested screening CLI (today: living-evidence's
  `LE` — state ledger, fail-closed citation gate, fail-open dual-reviewer+tiebreaker relevance
  judge). This skill becomes a thin pass-through to that CLI.
- **Standalone mode** — no such backend. This skill owns a lightweight state file and does LLM-only
  screening itself (fail-open, no citation gate).

Both modes end with the exact same **kind** of output — a set of accepted/rejected/needs-review
papers — but in mode-specific shapes documented under "Output contract" below. Downstream skills
read whichever shape matches the mode that ran.

## Setup — detect the backend

Before doing anything else, determine which mode to run in:

1. Ask (or infer from context) whether the current project has a living-evidence-style CLI: a
   Python wrapper (commonly `LE() { python -m living_evidence.tools.schema.cli "$@"; }`) plus a
   `config.json` with `citation_verify_cmd` set.
2. If yes: run `LE --help` (with `--config` pointing at that config.json). If it lists `intent` and
   `find`, and `citation_verify_cmd` resolves to a runnable command — **structured-backend mode**.
3. Otherwise, or if the CLI/config is present but broken (e.g. `citation_verify_cmd` unset or the
   gate unreachable) — **standalone mode**, and tell the user: "No working citation-gated screening
   backend found — running standalone (LLM-only screening, no citation verification)."
4. Record the chosen mode; do not re-check per phase.

## Phase — Protocol (PICOS / PICO intent)

Interview the user **one component at a time** (never dump all questions in one message):

- Research objective — what question is this literature search answering?
- Population (P) — who/what?
- Intervention (I) — the exposure/treatment/intervention of interest.
- Comparator (C) — any/none, or a specific comparator.
- Outcome (O) — the outcome(s) of interest.
- Study design / data source type — human studies only? preclinical excluded? claims/EHR/registry
  preference?

Then turn the confirmed PICOS into a few numbered, checkable inclusion/exclusion rules, and author
a `scope_string` — a rich, multi-criterion paragraph making every boundary explicit (a one-line
scope silently picks one boundary; spell out unions/exclusions when that's the intent).

**Confirm before persisting** (lit-search convention — show the full protocol, get an explicit OK):

- **Structured-backend mode**: persist via
  `LE intent --store "$STORE" --from /tmp/le-protocol.json` (see living-evidence's own CLI docs for
  the exact JSON shape: `research_question`, `picos`, `inclusion`, `exclusion`, `scope_string`).
  Use `LE intent-refine` first if the user's wording stays vague and an AI-assisted second opinion
  would help (read-only, never changes the protocol itself).
- **Standalone mode**: write `pico.md` and initialize `search_state.json` under
  `{base_folder}/literature-search/{slug}/`:

  ```markdown
  # PICO — {slug}

  - Research objective: ...
  - P: ...
  - I: ...
  - C: ...
  - O: ...
  - Data source type: ...

  Resource paths: {resource_paths as comma-separated list}
  ```

  ```json
  {
    "slug": "{slug}",
    "base_folder": "{base_folder}",
    "current_phase": "search",
    "resource_paths": [],
    "queries_by_source": {},
    "refined_include_keywords": [],
    "refined_exclude_keywords": [],
    "phase_counts": {
      "retrieved": 0, "deduped": 0, "auto_include": 0, "auto_exclude": 0,
      "human_reviewed": 0, "included": 0
    },
    "retrieved_by_source": {}
  }
  ```

### Resource path selection (standalone mode only)

Determine available sources, present them, and let the user multi-select (structured-backend mode
skips this — it always searches PubMed [+ ClinicalTrials.gov when `--focus all`] via `LE find`):

| Source | Guide | Availability check |
|---|---|---|
| CSV/Excel Database | `data_source/database/guide.md` | user provides a `.csv`/`.xlsx` path |
| Paperclip | `data_source/paperclip/guide.md` | `paperclip config` shows `Auth: ✓` |
| PubMed | `data_source/pubmed/guide.md` | always available |
| MEDLINE | `data_source/medline/guide.md` | always available (PubMed E-utilities + `medline[sb]`) |
| Web of Science | `data_source/wos/guide.md` | `chrome-devtools` MCP registered + active WoS session |
| Embase | `data_source/embase/guide.md` | `ELSEVIER_API_KEY` env var set |
| Scopus | `data_source/scopus/guide.md` | `SCOPUS_API_KEY` env var set |
| Web Search | `data_source/web/guide.md` | fallback only, always available |

Store the selection as `resource_paths` in `search_state.json`.

## Phase — Search

**Structured-backend mode:**

```bash
LE find "<query>" --store "$STORE" --config "$CFG" --retmax 25 --focus rwd
```

Show the query + PICO breakdown before running it (see living-evidence's own protocol-gate
convention — three parts: the verbatim PubMed query, which PICO facets it does/doesn't encode, and
the retrieval knobs like `--focus`/`--retmax`/date window). Get an explicit OK before searching.
`LE find` handles retrieval, dedup, the relevance judge, and the citation gate internally — nothing
further is needed from this skill in this mode.

**Standalone mode:** for each source in `resource_paths`, open its guide (table above), generate 3
queries (narrow/broad/data-source styles — see any guide for the exact per-source syntax), present
all query sets grouped by source, and get a per-source human review/edit gate before running any of
them. Once approved, execute each source's queries per its guide, collecting at minimum
`{paper_id, title, abstract, source, round}` per result, and track counts in
`retrieved_by_source[{source}]`.

Then cross-source dedup: primary key PMID (keep the higher-priority source on collision — priority
order: database > paperclip > pubmed > medline > embase > wos > scopus > web), secondary key
normalized DOI, tertiary ≥90% fuzzy title match (flag for review, don't auto-discard). Write the
deduplicated corpus to `all_records_dedup.json`. Update `phase_counts.retrieved`/`deduped`.

## Phase — Screen

**Structured-backend mode:** screening already happened inside `LE find` (dual-reviewer +
tiebreaker judge, fail-open on judge outage; citation gate, fail-closed on unverifiable
identifiers). Present results by reading the store, not re-deriving:
- Accepted: `$STORE/studies/*.json` — title + `relevance.confidence` + `verification.status`.
- Rejected: `$STORE/_rejected/*.json` — title + `relevance.reason`.
- Queued (citation gate couldn't verify): `$STORE/_queue/*.json` — title + `verification.note`.

**Standalone mode:**

1. For each deduped record missing an abstract, fetch one (PubMed `efetch` batch for PMIDs, CrossRef
   for DOI-only records; leave `abstract: null` if neither resolves — these go straight to human
   review).
2. LLM pre-screen each record with an abstract: call
   `scripts/_openrouter_call.py --model <model> --prompt-file <path> --output-file <path> --api-key <key>`
   with a prompt containing the reference PICO, the abstract, and exclude keywords, asking for JSON:
   `{decision: include|exclude|unsure, confidence: high|low, reasoning, extracted_objective, extracted_P/I/C/O/DS, possible_keywords}`.
3. Route broadly toward human review — only auto-exclude on clear off-topic (LLM `exclude`+`high`
   AND no I/O overlap, or a preprint source like medRxiv/bioRxiv/SSRN), only auto-include on clear
   on-topic (LLM `include`+`high` AND I and O both match). Everything else, including `abstract: null`
   and any `unsure`/`low-confidence`/mixed signal, goes to human review. **When in doubt, surface to
   human.**
4. Append every record to `screening_results.jsonl` (append-only) with the shape:
   `{paper_id, title, abstract, source, round, llm_decision, llm_confidence, llm_reasoning, extracted_objective, extracted_P, extracted_I, extracted_C, extracted_O, extracted_DS, possible_keywords, human_decision: null, human_override: false, final_decision: "include"|"exclude"|"pending", comment: null, timestamp}`.
5. Human review gate: for each `final_decision: "pending"` record, present title/authors/year/journal,
   a PICO comparison table (your PICO vs. extracted PICO), the full abstract, a keyword-match table,
   and the LLM's decision+reasoning. Ask Include/Exclude. If `possible_keywords` is non-empty (or an
   include keyword matched in an excluded paper), also offer to update
   `refined_include_keywords`/`refined_exclude_keywords`. Update the record's `human_decision`,
   `human_override`, `final_decision`, `comment`, `timestamp` in place.
6. Update `phase_counts.auto_include`/`auto_exclude`/`human_reviewed`/`included`.

**Resume (standalone mode):** re-entering this phase reads `screening_results.jsonl` for already-
screened `paper_id`s and skips them — safe to stop and restart mid-screen.

## Output contract

This is what downstream skills/projects read — do not change these shapes without updating every
consumer:

- **Structured-backend mode**: `$STORE/studies/*.json` (accepted), `$STORE/_rejected/*.json`,
  `$STORE/_queue/*.json` — unchanged from living-evidence's existing store format. living-evidence's
  own Phase 2 (extract) reads these directly.
- **Standalone mode**: `screening_results.jsonl` filtered to `final_decision != "pending"` —
  unchanged from `tte-paper-search`'s existing schema. Any downstream layer that already consumes
  that file (e.g. a scoring/snowball/output phase) needs no changes.

## Error handling

- **Ambiguous backend** (config present but `citation_verify_cmd` unset/broken): fail open into
  standalone mode with an explicit warning — do not silently run structured-backend mode against a
  non-functional gate.
- **Per-source adapter unavailable** (no Paperclip auth, no WoS MCP, missing API key env var): mark
  that source unavailable in the resource-path selection step; never fail the whole run over one
  missing source.
- **Network/LLM outage during standalone screening**: fail open — surface the record to human review
  rather than dropping it silently.
- **Command prints an error** (structured-backend mode): surface it verbatim, same as
  living-evidence's own error-handling convention; do not retry blindly.

## Delegation & layering

This skill owns intent-gathering, source selection, query generation/review, search execution, dedup,
and (in standalone mode only) LLM screening. It does **not** own: citation verification or the
dual-reviewer judge (those live in living-evidence's tested `tools/`, called via `LE find` in
structured-backend mode); claim extraction, review, or synthesis (living-evidence Phase 2–5); or
relevance scoring, snowball citation-chasing, re-search offers, or PRISMA output tables (those are
project-specific downstream layers, e.g. `tte-paper-search`'s Phases 5–8).
```

- [ ] **Step 2: Verify the file has no unresolved template markers**

Run:
```bash
grep -nE '\{\{|TBD|TODO' "f:/github/living-evidence/skills/literature-search/SKILL.md" || echo "clean"
```
Expected: `clean` (the `{slug}`/`{base_folder}` braces are single-brace path placeholders consistent
with living-evidence's and tte-paper-search's own existing convention, not double-brace template
markers — this check only catches accidental `{{...}}`/TBD/TODO leftovers).

- [ ] **Step 3: Commit**

```bash
cd "f:/github/living-evidence"
git add skills/literature-search/SKILL.md
git commit -m "literature-search: add phase-gated skill with structured/standalone backend detection"
```

---

### Task 4: Trim living-evidence's own SKILL.md to delegate Phase 0/1

**Files:**
- Modify: `living-evidence/skills/living-evidence/SKILL.md:35-111` (the "Phase 0 — Intent" and
  "Phase 1 — Find + Screen" sections, currently lines 35–111 per the version read during design)

- [ ] **Step 1: Replace the two phase sections with a delegation pointer**

Replace the full text from the `## Phase 0 — Intent (clarify, then persist)` heading through the
end of the `## Phase 1 — Find + Screen` section (i.e. everything from `## Phase 0 — Intent` up to
but not including `## Coordinate — where are we / what's next`) with:

```markdown
## Phase 0/1 — Intent + Find + Screen

Delegate to the shared **`literature-search`** skill for PICOS intent, multi-source search, and
screening. It auto-detects that this project has a working `LE` CLI + citation gate and runs in
**structured-backend mode** — meaning it drives `LE intent`/`LE find` exactly as this project
always has (state ledger, fail-closed citation gate, fail-open dual-reviewer+tiebreaker judge); no
behavior changes for GLP-1 runs.

Before invoking it, tell the user the GLP-1-specific defaults it should apply during the PICOS
interview (do not hardcode these into `literature-search` itself — they are this project's
defaults, not a general default):

- Population — default boundary is the **Union**: *patients with cancer, OR general population for
  cancer-risk studies*. Confirm or narrow with the user.
- Intervention — GLP-1 receptor agonist (any agent), unless the user narrows.
- Outcome — default is **any outcome** (cancer-specific AND non-cancer: cardiovascular, surgical,
  mortality, QoL). Confirm or narrow with the user.
- Design focus for Search — default `--focus rwd` (real-world-data observational studies; excludes
  RCTs/meta-analyses/systematic reviews and skips the ClinicalTrials.gov stream). Pass `--focus all`
  to widen.

`literature-search`'s own SKILL.md documents the full Setup/Protocol/Search/Screen flow, the
`LE intent-refine` AI-assist option, and the output contract (`$STORE/studies|_rejected|_queue/*.json`)
that Phase 2 (extract) below reads from. Never run Phase 0/1 unprompted — confirm before searching
(find makes live API calls).
```

- [ ] **Step 2: Verify the rest of the file is untouched and still internally consistent**

Run:
```bash
grep -n "^## Phase" "f:/github/living-evidence/skills/living-evidence/SKILL.md"
```
Expected: `## Phase 0/1 — Intent + Find + Screen`, followed by `## Phase 2 — Extract ...`,
`## Phase 3 — Review ...`, `## Phase 4 — Synthesize ...`, `## Phase 5 — Refresh ...` — in that order,
with nothing renumbered or duplicated. Also confirm `## Coordinate — where are we / what's next`
still appears once, immediately after the new Phase 0/1 section (matching the original ordering).

- [ ] **Step 3: Commit**

```bash
cd "f:/github/living-evidence"
git add skills/living-evidence/SKILL.md
git commit -m "living-evidence: delegate Phase 0/1 to the shared literature-search skill"
```

---

### Task 5: Trim tte-paper-search's SKILL.md to delegate Phases 0–4

**Files:**
- Modify: `tte-skills/.claude/skills/tte-paper-search/SKILL.md:73-556` (everything from
  `## Phase 0 — Setup` through the end of `## Phase 4 — Screening Gate`, i.e. up to but not
  including `## Phase 5 — Score`)

- [ ] **Step 1: Replace Phases 0–4 with a delegation pointer**

Replace the full text from `## Phase 0 — Setup` through the end of the `## Phase 4 — Screening
Gate` section (stop right before `## Phase 5 — Score`) with:

```markdown
## Phase 0–4 — Setup, Protocol, Search, Dedup+Pre-screen, Screening Gate

Delegate to the shared **`literature-search`** skill (installed as a Claude Code plugin) for PICO
intake, multi-source query generation, search execution, dedup, and screening. This project has no
`LE`-style CLI, so it auto-detects **standalone mode**: it owns its own `search_state.json` /
`screening_results.jsonl`, generates queries per selected source using the same
`data_source/<source>/guide.md` files this skill used to carry directly (pubmed, medline, embase,
wos, scopus, paperclip, database, web), and screens with LLM-only judgment (fail-open, no citation
gate).

Tell `literature-search` the TTE-specific framing before Setup runs:

- Extract PICO with a **data source type** field alongside P/I/C/O (claims / EHR / registry) — this
  project's scoring in Phase 5 depends on it.
- Query styles per source should follow the narrow/broad/data-source pattern (TTE-explicit +
  cohort/observational terms + data-source terms), with the standard mandatory exclusions
  (`NOT (letter[pt] OR comment[pt] OR editorial[pt] OR preprint[pt])` for PubMed/MEDLINE-family
  sources, and each source's equivalent per its guide).

When `literature-search` finishes, it leaves `screening_results.jsonl` filtered to
`final_decision != "pending"` at `{base_folder}/literature-search/{slug}/` — unchanged shape from
what this skill produced before. Phase 5 (Score) below reads that file exactly as it always has;
point it at that path instead of this skill's old in-place output.

**Resume:** `literature-search` handles its own resume (skips already-screened `paper_id`s); this
skill's `:resume` command should simply re-invoke it for Phases 0–4, then continue at whichever of
Phase 5–8 `search_state.json`'s `current_phase` indicates.
```

- [ ] **Step 2: Verify the surviving structure**

Run:
```bash
grep -n "^## Phase" "f:/github/tte-skills/.claude/skills/tte-paper-search/SKILL.md"
```
Expected: `## Phase 0–4 — Setup, Protocol, Search, Dedup+Pre-screen, Screening Gate`, followed by
`## Phase 5 — Score`, `## Phase 6 — Snowball`, `## Phase 7 — Re-search Offer`, `## Phase 8 — Output`
— in that order. Also confirm the `## Folder Structure`, `## Resource Path Selection`, and
`## Common Mistakes` sections (outside the replaced range) are still present and unchanged.

- [ ] **Step 3: Commit**

```bash
cd "f:/github/tte-skills"
git add .claude/skills/tte-paper-search/SKILL.md
git commit -m "tte-paper-search: delegate Phases 0-4 to the shared literature-search skill"
```

(If `tte-skills` is not a git repo, or this branch/remote setup differs from living-evidence's,
skip the commit and just leave the file modified — confirm with the user how they track changes in
that repo before committing.)

---

### Task 6: Package `literature-search` as a personal Claude Code plugin

**Files:**
- Create: `living-evidence/.claude-plugin/plugin.json`
- Create: `living-evidence/.claude-plugin/marketplace.json`

This makes the skill installable by name from `tte-skills` (and future projects) instead of copied
in. Both files follow the same shape as installed plugins already on this machine (see
`~/.claude/plugins/marketplaces/academic-research-skills/.claude-plugin/plugin.json` and
`~/.claude/plugins/marketplaces/claude-plugins-official/.claude-plugin/marketplace.json` for the
reference shape used here).

- [ ] **Step 1: Write `plugin.json`**

```json
{
  "name": "literature-search",
  "description": "Turn a research question into a screened literature corpus: PICOS/PICO intent, multi-source search (PubMed, MEDLINE, Embase, Web of Science, Scopus, Paperclip, CSV/database, web fallback), dedup, and LLM relevance screening. Auto-detects a tested citation-gated screening backend when present, else runs standalone.",
  "author": {
    "name": "teddy"
  },
  "keywords": [
    "literature-review",
    "systematic-review",
    "pico",
    "picos",
    "screening",
    "pubmed",
    "evidence-synthesis"
  ]
}
```

- [ ] **Step 2: Write `marketplace.json`**

```json
{
  "$schema": "https://anthropic.com/claude-code/marketplace.schema.json",
  "name": "teddy-personal-skills",
  "description": "Personal marketplace for skills shared across teddy's projects.",
  "owner": {
    "name": "teddy"
  },
  "plugins": [
    {
      "name": "literature-search",
      "description": "Turn a research question into a screened literature corpus: PICOS/PICO intent, multi-source search, dedup, and LLM relevance screening.",
      "source": {
        "source": "local",
        "path": "skills/literature-search"
      }
    }
  ]
}
```

- [ ] **Step 3: Validate both files parse as JSON**

Run:
```bash
python3 -c "import json; json.load(open('f:/github/living-evidence/.claude-plugin/plugin.json'))" && echo "plugin.json OK"
python3 -c "import json; json.load(open('f:/github/living-evidence/.claude-plugin/marketplace.json'))" && echo "marketplace.json OK"
```
Expected: `plugin.json OK` then `marketplace.json OK`.

- [ ] **Step 4: Register the marketplace and confirm the plugin resolves**

Run (this talks to the local Claude Code plugin system, not a network service):
```bash
claude plugin marketplace add "f:/github/living-evidence"
claude plugin list
```
Expected: `literature-search` appears in the plugin list. If the `source: "local"` shape above is
rejected by the installed Claude Code version, check
`~/.claude/plugins/marketplaces/*/​.claude-plugin/marketplace.json` for the `source` shape that
version actually expects (e.g. some versions require a `git-subdir` source even for same-repo
paths) and adjust `marketplace.json` to match — do not guess silently, report the exact accepted
shape back before finalizing.

- [ ] **Step 5: Install into `tte-skills` and confirm the skill is visible there**

Run:
```bash
cd "f:/github/tte-skills"
claude plugin install literature-search@teddy-personal-skills
```
Then start a Claude Code session in `tte-skills` and confirm `literature-search` appears in its
available-skills listing.

- [ ] **Step 6: Commit**

```bash
cd "f:/github/living-evidence"
git add .claude-plugin/plugin.json .claude-plugin/marketplace.json
git commit -m "literature-search: package as a personal Claude Code plugin"
```

---

### Task 7: End-to-end dry runs (this plan's substitute for automated tests)

Per the design spec's Testing section: no new pytest suite (this is prompt-only, matching
`tte-paper-search`'s existing testing posture). Instead, dry-run both modes with a subagent before
calling this done.

**Files:** none (verification only)

- [ ] **Step 1: Dry-run structured-backend mode**

Dispatch a subagent (or do this yourself in a scratch shell) with: "Using
`living-evidence/skills/literature-search/SKILL.md`, run its Setup phase against the
`living-evidence` repo at `f:/github/living-evidence` with an existing or newly-`init`'d store under
`stores/literature-search-dryrun/`. Confirm it detects structured-backend mode (finds `LE --help`
listing `intent`/`find`, and `config.json`'s `citation_verify_cmd` resolves). Stop before making any
live API call (do not actually run `LE find` against PubMed) — just confirm mode detection and that
it would construct a correct `LE intent --from ...` call from a sample PICOS answer set."

Expected: subagent reports structured-backend mode detected correctly, and shows the `LE intent`
invocation it would make.

- [ ] **Step 2: Dry-run standalone mode**

Dispatch a subagent with: "Using `living-evidence/skills/literature-search/SKILL.md`, run its Setup
phase against a bare temp directory with no `LE` CLI, no `config.json`. Confirm it detects
standalone mode and correctly writes `pico.md` + initializes `search_state.json` in the shape this
SKILL.md specifies, for a sample PICO (make up a simple one, e.g. population='adults with
hypertension', intervention='ACE inhibitors'). Do not make any live network/API calls — just
confirm the files it would write and their shape match `tte-paper-search`'s existing
`search_state.json` schema (compare field names against
`f:/github/tte-skills/.claude/skills/tte-paper-search/SKILL.md`'s Phase 0 Step 9 JSON block)."

Expected: subagent reports standalone mode detected correctly, and the `search_state.json` shape it
produced has the same top-level keys as `tte-paper-search`'s existing schema
(`slug, base_folder, current_phase, resource_paths, queries_by_source, refined_include_keywords,
refined_exclude_keywords, phase_counts, retrieved_by_source`).

- [ ] **Step 3: Report any mismatch found in Steps 1–2 and fix `SKILL.md` before considering this plan complete**

If either dry run surfaces a wording ambiguity or schema mismatch, edit
`living-evidence/skills/literature-search/SKILL.md` directly to fix it, re-run the affected dry run,
and commit the fix (`git commit -m "literature-search: fix <what>"`) before moving on.

---

## Post-plan note for the reader

Tasks 4–5 intentionally leave living-evidence's `tools/` Python package and tte-skills'
`tte-paper-search/scripts/*.py` (scoring, snowball, download helpers) completely untouched — this
plan only moves and generalizes the *prompt* layer for intent+search+screen. Do not expand scope
into refactoring those Python files as part of this plan.
