# Design: shared `literature-search` module (Phase 0 Intent + Phase 1 Find+Screen, generalized)

Date: 2026-07-30

## Problem

`living-evidence`'s Phase 0 (Intent: PICOS + inclusion/exclusion) and Phase 1 (Find + Screen) are
currently written as GLP-1-specific prose inside `skills/living-evidence/SKILL.md`, backed by the
repo's tested `LE` CLI (`intent`, `find` — state ledger, citation gate, dual-reviewer+tiebreaker
judge).

A second, unrelated repo (`tte-skills`, at `F:\github\tte-skills`) has a skill,
`tte-paper-search`, that does the same *kind* of work — PICO interview, multi-source query
generation, search, dedup, LLM screening — but as a pure prompt-driven skill (no backing tested
library), with its own multi-source adapters (PubMed, MEDLINE, Embase, Web of Science, Scopus,
Paperclip, CSV/database import, web fallback) and its own state file
(`search_state.json`/`screening_results.jsonl`).

The two implementations duplicate the same intent: turn a research question into a screened
literature corpus. This design extracts that shared intent into one reusable module so future
projects don't reimplement it.

## Non-goals

- No new tested Python core. living-evidence's `tools/` package and its ~570-test suite are not
  touched by this work.
- tte-paper-search's TTE-specific phases (Score / Snowball / Re-search offer / Output —
  `included.md`, PRISMA counts) are **not** absorbed into the shared module. They stay in
  `tte-skills` as a downstream layer.
- No change to living-evidence's Phase 2–5 (extract, review, synthesize, refresh).

## Architecture

A new skill, `skills/literature-search/`, built inside the `living-evidence` repo (co-located with
the CLI it optionally calls, for easy iteration), and later packaged as a personal Claude Code
plugin so other repos (`tte-skills`, future ones) enable it by name instead of copying files.

It is prompt-driven and detects, at its own Setup phase, which of two modes to run in:

### Structured-backend mode

Used when the host project has a living-evidence-style tested CLI available: a `PY`/`LE`
wrapper and a `--config config.json` whose `citation_verify_cmd` is set (the same detection the
`living-evidence` skill already performs today in its own Setup section).

In this mode the skill is a thin pass-through: Intent maps to `LE intent` (+ `intent-refine` for
AI-assisted PICOS wording), Find+Screen maps to `LE find`. State lives in the project's
`state.json`/store exactly as it does today — the state ledger, fail-closed citation gate, and
fail-open dual-reviewer+tiebreaker relevance judge are unchanged. The shared skill contributes
*only* the phase-gating prompts and presentation conventions (show query + PICO breakdown before
searching, present accepted/rejected/queued after); living-evidence's Python `tools/` owns all
actual logic, same as before this change.

### Standalone mode

Used when no such backend is detected (e.g. `tte-skills`, or any bare project). The skill owns a
lightweight state file, `search_state.json`, modeled directly on `tte-paper-search`'s existing
schema (`slug`, `resource_paths`, `queries_by_source`, `refined_include_keywords/exclude_keywords`,
`phase_counts`, `retrieved_by_source`).

Phases:
- **Setup** — slug/base folder, resource-path availability probing (Paperclip auth,
  `chrome-devtools` MCP for WoS, `ELSEVIER_API_KEY`/`SCOPUS_API_KEY` env vars, CSV/Excel path,
  PubMed/MEDLINE/web always available), PICO extraction interview, human confirmation gate.
- **Protocol** — per-source query generation (narrow/broad/data-source styles), human review/edit
  gate per source, keyword-set extraction into `refined_include_keywords`/`refined_exclude_keywords`.
- **Search** — run each source's adapter, cross-source dedup (PMID → DOI → fuzzy title).
- **Dedup + Pre-screen** — abstract fetch, LLM pre-screen (include/exclude/unsure + extracted PICO
  + candidate keywords), broad auto-include/auto-exclude routing biased toward surfacing to human
  review.
- **Screening Gate** — per-paper human review with full PICO comparison panel, keyword-set
  refinement prompts, append to `screening_results.jsonl`.

Screening here is LLM-only and fail-open (no citation gate) — same posture tte-paper-search has
today; standalone mode does not claim citation-gate-grade rigor.

### Components

1. `skills/literature-search/SKILL.md` — the phase-gated orchestrator described above, with an
   explicit backend-detection step at Setup.
2. `skills/literature-search/data_source/<source>/guide.md` — one guide per source (pubmed,
   medline, embase, wos, scopus, paperclip, database, web), carried over from
   `tte-paper-search/data_source/*/guide.md` largely verbatim — these are source-specific query
   syntax and fetch mechanics, not PICOS- or TTE-specific.
3. `skills/literature-search/scripts/_openrouter_call.py` — a minimal OpenRouter caller for
   standalone-mode LLM screening (ported from `tte-paper-search/scripts/`), since standalone mode
   cannot import `living_evidence`'s agent package.
4. `.claude-plugin/plugin.json` (+ a personal marketplace entry) — packaging so `tte-skills` and
   future repos can add the skill by name rather than copy it in.

## Data flow / output contract

Regardless of mode, the skill leaves behind a normalized screened corpus that downstream,
mode-specific consumers can read without caring which mode produced it:

- Structured-backend mode: `$STORE/studies/*.json` (accepted), `$STORE/_rejected/*.json`,
  `$STORE/_queue/*.json` — unchanged shape, already consumed by living-evidence's Phase 2 extract.
- Standalone mode: `screening_results.jsonl` filtered to `final_decision != "pending"` — unchanged
  shape, already the shape `tte-paper-search`'s Phase 5 (Score) reads today.

Because both output shapes are exactly what each downstream consumer already expects, no changes
are required to living-evidence's Phase 2 or to tte-paper-search's Phase 5–8 logic.

## Rollout

- `living-evidence/skills/living-evidence/SKILL.md`: replace the "Phase 0 — Intent" and "Phase 1 —
  Find + Screen" sections with a pointer to invoke `literature-search` in structured-backend mode,
  passing through the GLP-1-specific PICOS defaults (Union population/outcome boundary, RWD focus)
  as configuration/interview answers rather than hardcoded skill prose. Phase 2–5 sections are
  untouched.
- `tte-skills/.claude/skills/tte-paper-search/SKILL.md`: replace Phases 0–4 (Setup, Protocol,
  Search, Dedup+Pre-screen, Screening Gate) with a pointer to invoke `literature-search` in
  standalone mode. Phases 5–8 (Score, Snowball, Re-search offer, Output) remain in
  `tte-paper-search`, reading `screening_results.jsonl` as they do today.
- living-evidence's `tools/` Python package, its CLI, and its test suite are not modified.

## Error handling

- **Ambiguous backend detection** (a `config.json` exists but `citation_verify_cmd` is unset or the
  gate is unreachable): fail open into standalone mode with an explicit warning to the user —
  mirrors living-evidence's existing "no `openrouter_api_key`" fail-open pattern.
- **Per-source adapter unavailable** (Paperclip unauthenticated, WoS MCP not registered, API key
  env var unset): reuse tte-paper-search's existing availability-probing exactly — mark that source
  unavailable, do not fail the whole run.
- **Network/LLM outage during screening**: standalone mode is fail-open by design (surface to
  human review rather than silently drop); structured-backend mode keeps living-evidence's existing
  fail-open judge / fail-closed citation gate split.

## Testing

No new automated test suite — this is a prompt-driven skill, matching `tte-paper-search`'s current
testing posture (it has no automated tests either). Validation before rollout:

- Subagent dry-run of structured-backend mode against a real (or fixture) living-evidence store,
  confirming `LE intent`/`LE find` are invoked correctly and outputs land in the expected paths.
- Subagent dry-run of standalone mode against a bare directory with no CLI present, confirming
  correct fallback and `search_state.json`/`screening_results.jsonl` shapes match
  `tte-paper-search`'s current schema exactly (so tte-skills' Phase 5–8 needs no changes).
- Manual smoke check of the ported `_openrouter_call.py` helper.
- Follows `writing-skills` skill conventions for verifying a skill works before deployment.
