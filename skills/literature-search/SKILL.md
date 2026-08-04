---
name: literature-search
description: Turn a research question into a screened literature corpus — PICOS/PICO intent, multi-source search (PubMed, MEDLINE, Embase, Web of Science, Scopus, Paperclip, CSV/database import, web fallback), dedup, and LLM relevance screening. Auto-detects whether the host project has a tested screening backend (living-evidence's `LE` CLI with a citation gate + dual-reviewer judge) and delegates to it when present, else runs a standalone prompt-driven pipeline. Trigger on "search for papers", "screen literature", "find studies on", "systematic review search", "/literature-search", or when a downstream skill needs a screened corpus of papers.
version: 0.2.0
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

- **Structured-backend mode**: resolve `STORE="$REPO/stores/<slug>"` (agree `<slug>` with the user
  first). If `$STORE/state.json` does not exist yet, create it now: `mkdir -p "$STORE"` then
  `LE init "$STORE" --query "<short topic query>"`. Then persist the protocol:
  ```bash
  cat > /tmp/le-protocol.json <<'JSON'
  { "research_question": "...",
    "picos": {"population":"...","intervention":"...","comparator":"...","outcome":"...","study_design":"..."},
    "inclusion": ["...","..."], "exclusion": ["...","..."], "scope_string": "<the rich paragraph you authored>" }
  JSON
  LE intent --store "$STORE" --from /tmp/le-protocol.json
  ```
  `intent` echoes `{version, scope_string}`; re-running it later bumps the version and archives the
  prior (lineage preserved). Use `LE intent-refine --store "$STORE" --config "$CFG" --from /tmp/le-draft.json`
  first if the user's wording stays vague and an AI-assisted second opinion would help — it prints
  `{vague_fields, clarifying_questions, options, llm, note}` and is **read-only** (never changes the
  protocol itself; fails open to just the vagueness flags if `openrouter_api_key` is absent).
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
    "current_phase": 1,
    "resource_paths": [],
    "wos_session": { "authenticated": false },
    "embase_config": { "api_key_present": false, "insttoken_present": false },
    "queries_by_source": {},
    "queries": [],
    "refined_include_keywords": [],
    "refined_exclude_keywords": [],
    "phase_counts": {
      "retrieved": 0, "deduped": 0, "auto_include": 0, "auto_exclude": 0,
      "human_reviewed": 0, "included": 0, "snowball_new": 0
    },
    "retrieved_by_source": {}
  }
  ```

  `current_phase` uses the same numeric convention `tte-paper-search` always has (0=Setup,
  1=Protocol, 2=Search, 3=Dedup+Pre-screen, 4=Screening Gate, 5=Score, ...) — this file is the same
  `search_state.json` a downstream project-specific skill (e.g. `tte-paper-search`'s Phase 5 Score)
  continues reading and updating after this skill hands off, so keep it numeric, not a semantic
  string. Set `embase_config.api_key_present`/`insttoken_present` and `wos_session.authenticated`
  from the same availability probes used in "Resource path selection" below. Advance `current_phase`
  as each phase below completes: 2 once Protocol's query review is approved, 3 once Search
  finishes, 4 once Dedup+Pre-screen's automatic routing finishes, 5 once the Screening Gate's human
  review queue is empty — 5 is the handoff point to whatever downstream phase reads this file next.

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
them. Write approved queries to `queries_by_source[{source}]` (a list of `{round, style, text}`)
**and** append them to a flat top-level `queries` array (all queries across all sources, no
grouping) — the flat list is kept for a downstream re-search phase that iterates queries without
caring which source they came from.

Once approved, execute each approved query with `lit_search`'s CLI (`scripts/cli.py`) rather than
the raw curl/jq in each guide — the guides remain the syntax reference, this is the execution layer:

```bash
# pubmed / medline / web / embase / scopus — one query-based command
python scripts/cli.py search --source <source> --query "<query text>" \
  --output "{source}_q{round}.json"

# Web of Science — browser-export first (per data_source/wos/guide.md), then parse
python scripts/cli.py wos-parse --input wos_export.json --output wos_q1.json

# CSV/Excel database — PICO keywords, not a query string
python scripts/cli.py db-search --db <path> --P "..." --I "..." --C "..." --O "..." --DS "..." \
  --output database_q1.json

# Paperclip has no deterministic search call (its searches -> filter -> map flow is
# inherently multi-step and LLM-orchestrated) — follow its guide directly, then write
# its result set to a JSON file in the same {paper_id, title, abstract, source, round}
# shape as the other sources' output so it feeds into dedup below identically.
```

Then cross-source dedup — primary key PMID (keep the higher-priority source on collision — priority
order: database > paperclip > pubmed > medline > embase > wos > scopus > web), secondary key
normalized DOI, tertiary ≥90% fuzzy title match (flagged for review, not auto-discarded); the exact
rule lives in `lit_search/dedup.py`, not restated here:

```bash
python scripts/cli.py dedup --records *_q*.json --output all_records_dedup.json --state search_state.json
```

This writes `all_records_dedup.json`, a sibling `*_flagged.json` (the fuzzy-title matches to surface
for review — never auto-discarded), and updates `search_state.json`'s
`phase_counts.retrieved`/`deduped`/`retrieved_by_source` in place.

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
2. Write a `pico.json` (`{research_objective, P, I, C, O, data_source_type}` — the same fields as
   `pico.md`, JSON-shaped for the CLI) and run:
   ```bash
   python scripts/cli.py screen --records all_records_dedup.json --results screening_results.jsonl \
     --pico-file pico.json --exclude-keywords "<comma-separated>" \
     --api-key <key> --model <model>
   ```
   This calls `lit_search.screen.screen_record` per record (the LLM pre-screen prompt + fail-open
   broad/narrow routing logic lives in `lit_search/screen.py`, not restated here — see its
   docstring for the exact rule: preprint sources and any record still missing an abstract route to
   `exclude`/`pending` without an LLM call; a clear on-topic or off-topic LLM signal auto-routes;
   everything else, including an LLM/network outage, surfaces to human review). It appends each new
   record to `screening_results.jsonl` in the shape:
   `{paper_id, title, abstract, source, round, llm_decision, llm_confidence, llm_reasoning, extracted_objective, extracted_P, extracted_I, extracted_C, extracted_O, extracted_DS, possible_keywords, human_decision: null, human_override: false, final_decision: "include"|"exclude"|"pending", comment: null, timestamp}`
   — unchanged from the shape this skill has always produced.
3. Human review gate: for each `final_decision: "pending"` record, present title/authors/year/journal,
   a PICO comparison table (your PICO vs. extracted PICO), the full abstract, a keyword-match table,
   and the LLM's decision+reasoning. Ask Include/Exclude. If `possible_keywords` is non-empty (or an
   include keyword matched in an excluded paper), also offer to update
   `refined_include_keywords`/`refined_exclude_keywords`. Update the record's `human_decision`,
   `human_override`, `final_decision`, `comment`, `timestamp` in place (`lit_search.state` has no
   helper for this in-place human-decision rewrite yet — read the JSONL, mutate the matching record,
   write it back with `lit_search.state.rewrite_screening_results`).
4. Update `phase_counts.auto_include`/`auto_exclude`/`human_reviewed`/`included`.

**Resume (standalone mode):** `cli.py screen` already does this — it reads `screening_results.jsonl`
for already-seen `paper_id`s via `lit_search.state.seen_paper_ids` and skips them, so re-running the
same command after a stop is safe.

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
