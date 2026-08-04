# Design: merge literature-search + tte-paper-search + tte-search-web into one module

Date: 2026-08-04

## Problem

Three implementations of the same PICO → multi-source search → screen pipeline exist today, and
none of them is actually one reusable thing:

1. **`skills/literature-search/`** (this repo, tracked, packaged as a Claude Code plugin) — the
   shared module produced by `docs/plans/2026-07-30-literature-search-module.md`. Owns Phases
   0–4 only (Setup, Protocol, Search, Dedup+Pre-screen, Screening Gate) by deliberate design —
   Phases 5–8 were declared a non-goal at the time ("stay in `tte-skills` as a downstream layer").
2. **`references/tte-paper-search/`** (gitignored local reference, not part of this repo) — the
   original full 0–8 pipeline this repo's skill was extracted from. Still the only place Score,
   Snowball, Re-search-offer, and Output (PRISMA table, `included.md`) exist, backed by real
   scripts (`score_filter_sort.py`, `download_papers_tte.py`, per-source adapter scripts) and an
   80-field extraction schema (`components.md`).
3. **`references/tte-search-web/`** (gitignored local reference) — a from-scratch reimplementation
   that drives the *same* 0–8 pipeline but PubMed-only, with a different screening design (sampled
   dual-reviewer triage instead of full-corpus single-pass), fronted by a FastAPI+SSE browser app
   living in an entirely separate repo (`f:/github/tte-skills/tte-search-website`) this repo has
   no reference to at all.

Concretely broken today: `skills/literature-search`'s 8 `data_source/*/guide.md` files were copied
verbatim from `tte-paper-search` (confirmed byte-identical by diff) and still hardcode
`.claude/skills/tte-paper-search/scripts/...` / `.claude/skills/tte-paper-search/data_source/...`
paths. Only `scripts/_openrouter_call.py` was ported; `search_database.py`, `embase_search.py`,
`scopus_client.py`, `wos_export.py`, `score_filter_sort.py`, `download_papers_tte.py`, `config.py`
exist only in the gitignored reference tree. Any user following the WoS/Embase/Scopus/database/web
guides in the shipped plugin today hits a dangling path.

More fundamentally: none of the three "pipelines" is executable code. Phases like Search and Dedup
are markdown prose telling an LLM what shell commands to run — the only real Python is a handful of
standalone scripts (`_openrouter_call.py`, `score_filter_sort.py`, `download_papers_tte.py`, and
the WoS/Embase/Scopus adapter scripts). A second interface (a web app) cannot "reuse pipeline logic"
if the logic is prose written for an LLM to interpret — it can only reuse the handful of scripts
that already exist as callable code. This design's core move is turning the deterministic parts of
the pipeline into an actual small Python package both interfaces call, while keeping the
judgment/interview parts (PICO intake, query drafting, screening) as LLM-driven — via Claude Code's
own reasoning in the skill interface, and via the same `_openrouter_call.py`-style OpenRouter helper
in the web interface.

## Decisions carried in from the user (2026-08-04)

- **Scope**: not decided yet — deferred. This plan sketches both options (§Scope options below) so
  the choice can be made after seeing the tradeoffs, before implementation starts on Milestone B.
- **Web interface**: build fresh, thin — do **not** port `tte-search-web`'s FastAPI+SSE app or its
  separate sampled/dual-reviewer screening design. The screening design that ships is the one
  `literature-search`/`tte-paper-search` already share (single-pass per-abstract, broad routing to
  human, fail-open) — one screening design, not two competing ones.
- **Location**: stays at `skills/literature-search/`, expanded in place. No new top-level package,
  no split into a thin-wrapper-over-an-independent-module layout.

## Non-goals

- Not porting `tte-search-web`'s FastAPI/SSE transport or its sampled dual-reviewer screening logic
  (superseded per the decision above — that design stays retired).
- Not touching living-evidence's own `tools/` Python package, its `LE` CLI, or its test suite —
  structured-backend mode continues to be a thin pass-through, unchanged.
- Not inventing a new extraction schema — if Milestone B (below) is taken, `components.md`'s
  existing 80-field schema is the one that ships, not a redesign.

## Architecture

Promote `skills/literature-search/` from "`SKILL.md` + prose guides + one loose script" into:

```
skills/literature-search/
  SKILL.md                     ← Claude Code orchestration prose (thin — calls into lit_search/)
  data_source/<source>/guide.md   ← per-source query syntax reference (kept, path refs fixed)
  paperclip.md
  lit_search/                  ← NEW: the actual reusable core, importable + CLI-callable
    __init__.py
    state.py                     search_state.json / screening_results.jsonl read-write, phase_counts
    dedup.py                     cross-source dedup: PMID > DOI > fuzzy title (≥90%), priority order
    sources/
      pubmed.py medline.py embase.py wos.py scopus.py paperclip.py database.py web.py
                                  ported from references/tte-paper-search's scripts + the guides'
                                  curl/bash snippets, turned into functions with an injectable
                                  HTTP client (mirrors this repo's own "injected fetcher" test
                                  convention — see CLAUDE.md)
    screen.py                    LLM pre-screen call + broad/narrow routing rules (wraps openrouter.py)
    openrouter.py                 renamed/kept from scripts/_openrouter_call.py, now importable
    score.py                     ← only if Milestone B is taken (wraps score_filter_sort.py's logic)
    snowball.py, download.py, output.py   ← only if Milestone B is taken
  web/                          ← NEW: thin browser front end, imports lit_search/ directly
    app.py                        minimal server (Flask or FastAPI — pick one, no SSE requirement)
    templates/ or static/
  scripts/
    cli.py                      thin argparse entry point over lit_search/, so Claude Code's Bash
                                 tool calls one stable interface instead of ad hoc one-off scripts
```

Both interfaces sit on the same core:

- **Claude Code skill** — `SKILL.md` keeps owning the conversational parts that must stay
  LLM-driven (PICO interview, query drafting per source, per-paper screening judgment presented via
  `AskUserQuestion`), but calls `python -m lit_search.cli <subcommand>` for every deterministic step
  (search execution, dedup, state read/write, scoring) instead of the current prose-described
  curl/jq pipelines. This mirrors the parent repo's own architecture split documented in
  `CLAUDE.md` — "framework-agnostic core, thin orchestration on top" — applied one level down, to
  this skill.
- **Web layer** — a small local server importing `lit_search` directly (no subprocess/HTTP hop
  needed since it's the same process). Presents a gate as an HTML page the human answers; the
  server itself makes the OpenRouter call for query drafting/screening (same `openrouter.py`
  module, same models config) rather than relying on a human driving Claude Code turn-by-turn.
  Recommended transport: plain request/response with the browser polling a `/status` endpoint and
  posting to `/gate/<id>/respond` — **not** `tte-search-web`'s blocking-HTTP-gate-call-in-a-thread
  pattern, which is harder to reason about and unnecessary for a single-user local tool. Confirm
  this transport choice (or an alternative) before Milestone C implementation starts — it wasn't
  part of the three decisions already made.

## Scope options (open decision, resolve before Milestone B)

| | Option 1 — stay at Phases 0–4 | Option 2 — absorb full 0–8 |
|---|---|---|
| What changes | Fix the dangling script/path bug; extract Phases 0–4 into `lit_search/` per the architecture above | All of Option 1, **plus** port Score/Snowball/Re-search-offer/Output into `lit_search/` (`score.py`, `snowball.py`, `download.py`, `output.py`), port `components.md`'s extraction schema |
| Downstream impact | `references/tte-paper-search` (or wherever it ends up living) keeps owning Phases 5–8 exactly as it does today, just pointed at the merged module's Phase-4 output | `tte-paper-search` as a separate skill becomes redundant — everything it does now lives in one module |
| Web interface completeness | Web UI can only drive Setup→Screening; scoring/snowball/output stay Claude-Code-only (or unbuilt) | Web UI can drive the entire pipeline end-to-end, matching what `tte-search-web` currently attempts |
| Effort | Smaller — Milestone A only | Larger — Milestone A + B, plus schema/test work for `components.md`'s 80 fields |
| Risk | Keeps the current three-way split alive (module still isn't "independent" end-to-end) | Real risk of scope creep into `components.md`'s very large extraction schema — that schema was never test-covered anywhere |

Recommendation if forced to choose now: **Option 1 first, Option 2 as a follow-on** — Milestone A
(fix the bug, extract the executable core, thin web layer over Phases 0–4) delivers the "one
independent module, two interfaces" goal for the part of the pipeline all three copies already
agree on. Milestone B is a second, separately-scoped plan once Option 1 has shipped and been used —
absorbing an 80-field, currently-untested extraction schema deserves its own design pass, not a
subsection of this one.

## Testing

This changes the testing posture from the original literature-search plan, which explicitly took
"no new tested Python core" as a non-goal (it was pure prompt layer then). Now that `lit_search/`
becomes real importable code (dedup, source adapters, state I/O, scoring), it should get pytest
coverage mirroring this repo's own convention: network calls go through an injected client/fetcher
so tests never touch PubMed/Embase/Scopus/OpenRouter live (see `CLAUDE.md`'s "Testing conventions"
section — `FakeGate`-style fakes, injected `post`/fetcher parameters). `scripts/cli.py` gets thin
argparse-level tests; `lit_search/dedup.py`, `state.py`, and `score.py` (if Milestone B) get direct
unit tests since their logic is pure and deterministic.

## Error handling

Unchanged from the existing design (`docs/specs/2026-07-30-literature-search-module-design.md`):
fail-open on LLM/network outage during standalone screening, per-source adapter unavailability marks
that source unavailable without failing the run, ambiguous backend detection fails open into
standalone mode with an explicit warning.
