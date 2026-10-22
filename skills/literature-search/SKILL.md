---
name: literature-search
description: Turn a research question into a screened literature corpus — PICOS/PICO intent, multi-source search (PubMed, MEDLINE, Embase, Web of Science, Scopus, Paperclip, CSV/database import, web fallback), dedup, and LLM relevance screening. Auto-detects whether the host project has a tested screening backend (living-evidence's `LE` CLI with a citation gate + dual-reviewer judge) and delegates to it when present, else runs a standalone prompt-driven pipeline. Trigger on "search for papers", "screen literature", "find studies on", "systematic review search", "/literature-search", or when a downstream skill needs a screened corpus of papers.
version: 0.12.0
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

Interview the user **one component at a time** (never dump all questions in one message). Any
component below may come back **blank** if it genuinely doesn't apply to this search or the user
has no opinion on it — asking about it is mandatory, filling it in is not; a blank keeps a simple
topic simple instead of forcing an artificial value onto it.

**A blank component means no filter on that component — not a guess at one.** That's a mechanism,
not just an attitude: a blank field contributes no clause to any source query, its keyword row
stays empty, and the AI term expansion is told to leave it empty rather than inventing terms for
it. A blank always beats a stale expansion, so clearing a component genuinely removes its filter.
Never quietly substitute a default for a blank.

- Research objective — what question is this literature search answering?
- Population (P) — who/what?
- Intervention (I) — the exposure/treatment/intervention of interest.
- Comparator (C) — any/none, or a specific comparator.
- Outcome (O) — the outcome(s) of interest.
- **Study design** — what the study *did*, as a multi-select (not free text) from
  `lit_search.protocol.STUDY_DESIGNS`: target trial emulation, new-user active-comparator cohort,
  cohort (other), case-control, self-controlled (SCCS / case-crossover), cross-sectional,
  randomized controlled trial.
- **Data source type** — what data it *ran on*, a separate multi-select from
  `DATA_SOURCE_TYPES`: administrative claims, electronic health records (EHR), disease or clinical
  registry, national health database, survey or prospective cohort, secondary analysis of trial
  data. Asking these as two questions rather than one free-text field is deliberate — "cohort on
  claims" and "cohort on registry data" are different searches, and each list maps onto its own
  query clause.
- **Study year period** — what publication date range? Default to the most recent 5 calendar years
  (`lit_search.protocol.default_year_period()`, e.g. `2022-2026`); confirm or let the user widen or
  narrow it.
- **Study type of interest** — what study designs should this search target (e.g. observational/
  cohort, target-trial-emulation specifically, RCT, or excluding case reports/reviews/editorials)?
  This is about the paper's *design*, distinct from the data-source question above.
- **Publication-type filters** — for each of **RCT**, **systematic review** and **meta-analysis**
  separately: include only, exclude, or no filter (the default)? These three get their own
  structured choice rather than living in the free-text study-type answer because they're the ones
  that map cleanly onto every source's own publication-type syntax, so the query builder can encode
  them deterministically. A TTE-focused search typically excludes systematic reviews and
  meta-analyses (they aren't original research — see `criteria-writing-rules.md`) and may exclude
  RCTs too when the review is observational-only; a review *about* the trial evidence would include
  them instead. Ask; don't assume either way.

Follow `PICO-writing-rules.md` (this skill's own reference, distilled from 79 real target-trial-
emulation studies and generalized beyond its vaccine-study source data to any exposure — drug,
device, procedure, behavioral intervention) for HOW to word P/I/C/O: this PICO seeds a literature
**search** across many not-yet-found studies, not a single already-completed study's exact
protocol, so each of Population/Intervention/Comparator/Outcome stays **one or two sentences**,
naming the general class a search should match — never a fabricated specific (an invented
enrollment-window length, a named registry/institution) the research objective didn't give. Follow
Comparator's four reusable design patterns (non-user, active comparator, not-yet-exposed,
alternative regimen) and Outcome's checkable-event convention. This is the same guide
`lit_search.narrow.draft_picos` embeds into its prompt, so a PICO drafted by a human following this
skill directly and one drafted through the AI-assist web form below read the same.

**Ask about every item above explicitly, every run — never silently default one from a prior run's
convention or skip it because it "seems obvious."** A real dry run skipped asking Study design
separately and logged its choice as "implicit, not asked separately — mirrors [an earlier] sample's
convention"; treat that as the failure mode to avoid, not a precedent to repeat. This mandate is
about SKIPPING THE QUESTION, not about the answer — leaving a component blank once asked (see
above) is fine and doesn't need a workaround or a placeholder value. The one exception:
if the user supplies source material to draft from (an existing abstract, a CSV/spreadsheet row, a
prior protocol) and explicitly asks to reduce interview back-and-forth, you may draft the full
protocol in one pass from that material instead of asking one component at a time — but you must
still present the complete drafted protocol (every field above, plus inclusion/exclusion below) for
one explicit confirmation before persisting; never skip confirmation just because the interview was
batched.

### Clarify inclusion & exclusion criteria

**These are SCREENING criteria — rules for deciding whether a paper the search finds belongs in
the review corpus.** They are not the patient-eligibility criteria of any one underlying TTE study
(an age threshold, an enrollment window, a care-setting exclusion) — those are properties of
whatever paper turns up, extracted later (Phase 2), never a gate on corpus membership here. If a
drafted criterion reads like "Include: patients who..." or "Exclude: patients with...", that's the
wrong kind of criterion for this list.

Turn the confirmed PICOS **plus the study year period and study type** into a few checkable rules,
**grouped by the component each one constrains** — `population`, `intervention`, `comparison`,
`outcome`, `study_design` (`lit_search.protocol.CRITERIA_CATEGORIES`) — each with its own
`include` and `exclude` bucket:

```
Population    include: Adults eligible for GLP-1 receptor agonist therapy (type 2 diabetes or obesity)
              exclude: Non-human or preclinical-only studies (in vitro, animal)
Outcome       include: Any cancer outcome; reports an effect estimate (HR, OR, RR, risk difference)
Study design  include: Observational / non-interventional, including target trial emulation
              exclude: Narrative reviews, editorials, commentaries, case reports without a primary analysis
```

**The bucket carries the direction, so criterion text takes no "Include:"/"Exclude:" prefix** —
writing "Include: adults…" inside the include bucket just says it twice. Every boundary just
confirmed must still show up as a criterion somewhere (study year period, study type and the
publication-type filters included), not live implicitly inside the PICOS fields. LE's ledger takes
two flat lists, so the categories flatten back down in category order on the way to
`to_le_intent_json`: `criteria` is the authoritative structure and `inclusion`/`exclusion` are
derived from it, never edited in parallel. Also state a **functional target-trial-emulation check**: accept a paper that
implements TTE's core components (a defined time zero, eligibility criteria, treatment strategies,
outcome definitions, and a stated confounding-control method) even when it never uses the phrase
"target trial emulation" — and exclude a paper that name-drops the term without actually
specifying a target trial or protocol; TTE is young enough as a named methodology that many
qualifying papers don't use the label. Don't restate the population/intervention/comparator/
outcome fields verbatim as their own criteria, though — a criterion only earns its place here if it
encodes a boundary not already captured by the PICO fields (a publication-type filter, the
functional TTE check, a domain-scope narrowing — not a repeat of P/I/C/O). These criteria are what
the Search phase shows for confirmation and what the Screen phase's accept/reject decision is
actually driven by (see below) — not optional bookkeeping.

Follow `criteria-writing-rules.md` (this skill's own reference, distilled from three published TTE-
literature systematic/scoping reviews' real "Eligibility criteria" sections — see
`references/tte_review_eligibility_examples.md`) for HOW to word each rule: one checkable fact per
clause, and the four recurring categories every TTE-literature screening protocol should cover
(publication/study type, topical fit stated as a claim about the paper's aim, the functional-TTE
check, and domain-scope narrowing when the review is narrower than "any TTE"). This is the same
guide `lit_search.narrow.draft_criteria` embeds into its prompt, so a criterion drafted by a human
following this skill directly and one drafted through the AI-assist web form below read the same.

Then author a `scope_string` — a rich, multi-criterion paragraph making every boundary explicit
(a one-line scope silently picks one boundary; spell out unions/exclusions when that's the intent).

### Optional: fillable web form

Instead of (or after) the conversational interview, offer a fillable web form — the same
optional-visual-alternative spirit as the batched-draft exception above, for a user who'd rather
fill fields directly than answer one at a time:

```bash
python scripts/cli.py protocol-ui --slug <slug> --output-dir <dir> --mode <standalone|structured-backend> \
  [--resource-paths pubmed,web,...] [--prefill <existing protocol.json>]
```

This generates a **self-contained static HTML file**, `protocol-<slug>.html` — no server, no
network, same convention as living-evidence's `review-ui`/`dashboard.html` (a committed template +
CLI-injected data; see `lit_search/protocol_ui.py` and `lit_search/protocol_ui_template.html`).
**Always auto-open it** (`open protocol-<slug>.html`) — don't make the user open it themselves.

**Fill order — query drafts BEFORE inclusion/exclusion.** The form's fields and AI-assist buttons
are laid out top-to-bottom in the order they should actually be used, and this matters: query
drafting reads only the PICOS/design/period/type fields (not inclusion/exclusion, which don't exist
yet at that point), so it comes first.

1. Research objective, then **"✨ Generate PICO, Design, period & type"** — one click drafts all 7
   fields (population/intervention/comparator/outcome/study_design/study_year_period/study_type)
   from just the objective, following `PICO-writing-rules.md` (see above); or fill them in by hand.
2. Each PICO field also has its own **"Narrow"** button — proposes up to 3 alternative wordings (+
   rationale) using that field's current text as context, even on an already-decent answer.
3. **Publication-type filters** — three dropdowns (RCT / systematic review / meta-analysis), each
   *Any (no filter)* by default, *Include only*, or *Exclude*. They feed the deterministic query
   builder directly, in each source's own syntax, and round-trip with the rest of the protocol.
   Note Embase/WoS/Scopus baseline-exclude reviews already; setting a review type to *Include only*
   lifts that baseline token for those sources rather than ANDing a requirement against its own
   negation (which would return nothing).
4. **"✨ Generate Query Drafts with AI"** — expands every component into short, high-signal term
   lists (merging near-duplicate synonyms instead of exploding into many; **one search term per
   entry** — the builder quotes each entry as an exact `[tiab]` phrase, so an entry like
   `"semaglutide OR Ozempic"` would match nothing and is split into two; commas inside parentheses
   do not split a term. When raw field text is used instead of AI terms, "Any <word> (…)" keeps the
   word as the term — "Any vaccine (…)" searches vaccine/vaccines, and AI term expansion gives better
   terms — generic placeholders such as "Any outcome (…)" mean no filter, and individual descriptor
   phrases like "not restricted" / "regardless of" are dropped without removing the other terms in
   the list), which the existing
   **deterministic** per-source query builder (PubMed/MEDLINE/Embase/WoS/Scopus, each with its own
   date-range and publication-type-exclusion syntax) then ORs together live — clearly labeled as a
   starting point, not the final confirmed query (the real clause-by-clause breakdown with
   rationale still happens in the Search phase below).
   - **Keywords are shown as one editable row per component** — population, intervention,
     comparator, outcome, study design, data source type, study type
     (`lit_search.protocol.KEYWORD_COMPONENTS`) — with the study year period and publication-type
     filters summarised beneath them. Editing a row rebuilds the drafts live; **clearing a row
     removes that component's clause entirely**, which is the keep-blank mechanism above.
   - **The generated query is itself editable**, per source, and a hand edit is what gets
     exported (`query_overrides`, with a *Reset to generated* button). Edits survive an AI-assist
     regenerate because they ride along in the protocol, so the user never loses a tweak by
     clicking another button.
   - **Don't export drafts built from raw field text.** Without the AI expansion, each component's
     terms are its field text split on commas — a PICO sentence becomes one exact phrase that
     matches no paper (a real run: 0 PubMed hits, versus 545 after AI drafting). In
     structured-backend mode **Export does this step for you**: if any component would still use
     raw field text, the click first runs "Generate Query Drafts with AI", then saves once the form
     reloads. If the AI step fails, the protocol is still saved, and the host is told which
     components stayed raw (`raw_drafts`) so it can warn. In standalone mode, run
     `protocol-draft-queries` yourself before exporting. Only keyword rows the user actually edited
     are exported as `keywords` — the seeded terms aren't, so they can't outrank a later AI expansion.
5. Click **"✨ Generate Inclusion & Exclusion Criteria with AI"** — sits at the top of the criteria
   section, right after Query drafts and before the Inclusion/Exclusion lists it fills in, so it's
   the first thing seen on entering that part of the form. Drafts both lists plus the `scope_string`
   from the research question and the PICO/design/period/type fields filled in above, following
   `criteria-writing-rules.md` (see above) and this skill's own "Clarify inclusion & exclusion
   criteria" conventions. Rows can still be added/edited by hand afterward.

**AI-assist buttons make no network call from the form itself** — clicking one `postMessage`s the
current in-browser draft to the embedding page (see below) and does nothing on its own when opened
standalone (e.g. via `file://`, with no host listening). A host that wants these to work shells out
to the matching CLI subcommand between the message and reloading the form:

```bash
python scripts/cli.py protocol-draft-picos --input <protocol.json> --output <result.json> \
  --api-key <key> --model <model>
python scripts/cli.py protocol-narrow --input <protocol.json> --output <result.json> \
  --api-key <key> --model <model> [--field <one PICOS field>] [--existing <prior result.json>]
python scripts/cli.py protocol-draft-queries --input <protocol.json> --output <result.json> \
  --api-key <key> --model <model>
python scripts/cli.py protocol-draft --input <protocol.json> --output <result.json> \
  --api-key <key> --model <model>
```

then regenerates `protocol-ui` with the posted draft as `--prefill` (`protocol-draft-picos`'s 7
fields, or `protocol-draft`'s `inclusion`/`exclusion`/`scope_string`, folded in first), plus
`--narrow-result` (narrow's suggestions panel) or `--term-expansion` (draft-queries' expanded term
lists, for the query builder to use in place of the raw field text) as applicable. All four make a
real OpenRouter call — see `lit_search/narrow.py` for the offline-testable logic underneath.

**Changed research question / PICO.** When the research question, a PICO field or the study-design
selection is edited after inclusion/exclusion criteria, a scope string, AI query terms or a hand-edited
query exist, the form shows a *"Your research question or PICO has changed"* prompt: **Regenerate
criteria & query drafts** (structured-backend only — posts `literature-search:regenerate-dependent`;
the host runs `protocol-draft` then `protocol-draft-queries` on the updated draft and regenerates the
form with both) or **Keep & edit manually** (dismisses it). Every message the form posts carries
`scope_baseline` — the scope those drafts came from. A host that regenerates the form *without*
re-drafting the criteria (narrow, draft-picos, draft-queries) passes it back as
`protocol-ui --scope-baseline <json>`, so the prompt survives the reload; after re-drafting the
criteria it omits it.

**Embedding in a host project's own web page.** Add `--shell-brand "<name>"` to also generate
`search-<slug>.html` — a small branded shell whose only content is an `<iframe>` embedding
`protocol-<slug>.html`. A host project that delegates to this skill (e.g. living-evidence) auto-opens
the *shell*, not the raw form, so the search UI appears inside its own page rather than a
foreign-looking one; literature-search stays unaware of the host beyond the brand string it's given.
See `lit_search/search_shell_template.html` / `generate_search_shell_html`.

The user clicks **Export protocol.json** (or **Export query drafts** — both send the same combined
payload; in structured-backend mode the form shows a single **Save protocol** button instead). In **structured-backend mode with a host embedding this form**, that click `postMessage`s
`{protocol, queries_by_source, raw_drafts}` straight to the host instead of downloading a file — the
host persists it directly (living-evidence's webapp does this: its embedding page listens for the
`literature-search:save` message and forwards it to its own save endpoint, keeping every source's
query from `queries_by_source`) so **the user never has to manually download and re-upload**. The
auto-AI-before-save handshake runs only when no query has been generated yet — some component is still
raw field text, there is no AI term expansion, and no source has its own query (hand-edited, or the saved
one a host prefills as `query_overrides`); otherwise Save just saves. The form posts `literature-search:draft-queries` with
`then_export: true`; the host runs `protocol-draft-queries`, regenerates and reloads the form, waits
for its `literature-search:ready`, then sends it `literature-search:export`. A host-requested export
always saves, so a failed AI step can't loop. In standalone mode (or structured-backend with no host
listening), the buttons fall back to downloading the file; hand it back and persist it with:

```bash
python scripts/cli.py protocol-save --input <exported protocol-<slug>.json> --slug <slug> \
  --output-dir <dir> --mode <standalone|structured-backend> \
  [--resource-paths pubmed,web,...] [--research-question "..."]
```

— which writes `protocol.json` + `pico.md` (standalone mode) or `le-protocol.json` ready for
`LE intent --from` (structured-backend mode). The exported JSON is already the exact `Protocol`
dataclass shape, so no transform happens in between. This does **not** skip confirmation: still
recap the imported protocol in conversation and get one explicit OK before persisting, same as the
batched-draft exception above.

**Keeping a host's website-based module honest.** A host project that embeds this form (e.g.
living-evidence's webapp) owns nothing beyond shelling out to the CLI subcommands above and
regenerating the form — it must not reimplement field order, button labels, or criteria wording
itself. If the form's order, buttons, or CLI subcommands above ever change, the host's shell-out
wiring needs no changes (it just passes different `--narrow-result`/`--term-expansion` files
through), but any doc/prose the host maintains describing this flow must be updated alongside this
section so the two never drift apart.

### Unified protocol schema

Both modes now populate the same fields — `lit_search.protocol.Protocol` (`research_objective`,
`population`, `intervention`, `comparator`, `outcome`, `study_design`, `study_year_period`,
`study_type`, `inclusion`, `exclusion`, `scope_string`) is the union of what used to be two separate
shapes (standalone's `pico.md` and structured-backend's `le-protocol.json`). Build one `Protocol`
instance and render it into whichever mode's persistence format applies below.

**Confirm before persisting** (lit-search convention — show the full protocol, get an explicit OK).
If the protocol came from the optional web form above, `protocol-save` already wrote
`le-protocol.json`/`protocol.json`+`pico.md` for you — the manual steps below are the path from a
conversational interview instead.

- **Structured-backend mode**: resolve `STORE="$REPO/stores/<slug>"` (agree `<slug>` with the user
  first). If `$STORE/state.json` does not exist yet, create it now: `mkdir -p "$STORE"` then
  `LE init "$STORE" --query "<short topic query>"`. LE's own tested `Picos`/`Protocol` schema
  (`living_evidence/tools/state/ledger.py`) has no dedicated `study_year_period`/`study_type`/
  `publication_types` fields — fold those into the inclusion/exclusion list and `scope_string`
  before persisting; do not invent new LE JSON fields. `Protocol.publication_type_criteria()`
  renders the publication-type half of that fold for you (at most one `Include:` line and one
  `Exclude:` line, e.g. `Exclude: systematic review, meta-analysis`); without it, the RCT/
  systematic-review/meta-analysis choices are silently lost at the LE boundary.
  `Protocol.to_le_intent_json()` produces exactly this shape:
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
- **Standalone mode**: save `protocol.json` — the full `Protocol` shape, via
  `lit_search.protocol.Protocol.save` — **and** render a human-readable `pico.md` from it with
  `Protocol.to_markdown(slug, resource_paths)`, both under
  `{base_folder}/literature-search/{slug}/`. `protocol.json` is what `cli.py screen`'s
  `--protocol-file` reads later (see Phase — Screen). Also initialize `search_state.json`:

  ```json
  {
    "slug": "{slug}",
    "base_folder": "{base_folder}",
    "current_phase": 1,
    "resource_paths": [],
    "wos_session": { "authenticated": false },
    "wos_config": { "api_key_present": false },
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
  string. Run `python scripts/cli.py sources-check --state search_state.json` to fill
  `embase_config`/`wos_config` (the same probe "Resource path selection" below uses); leave
  `wos_session` as-is, kept only for older downstream readers. Advance `current_phase`
  as each phase below completes: 2 once Protocol's query review is approved, 3 once Search
  finishes, 4 once Dedup+Pre-screen's automatic routing finishes, 5 once the Screening Gate's human
  review queue is empty — 5 is the handoff point to whatever downstream phase reads this file next.

### Resource path selection (standalone mode only)

Determine available sources, present them, and let the user multi-select (structured-backend mode
skips this — it always searches PubMed [+ ClinicalTrials.gov when `--focus all`] via `LE find`, plus
Embase/WoS when given `--embase-query`/`--wos-query`; see Phase — Search). Run `python scripts/cli.py sources-check` and
present its JSON as the table below; `api: false` with `manual_export: true` still means the source
is selectable, just through a manual export:

| Source | Guide | Availability check |
|---|---|---|
| CSV/Excel Database | `data_source/database/guide.md` | user provides a `.csv`/`.xlsx` path |
| Paperclip | `data_source/paperclip/guide.md` | `paperclip config` shows `Auth: ✓` |
| PubMed | `data_source/pubmed/guide.md` | always available |
| MEDLINE | `data_source/medline/guide.md` | always available (PubMed E-utilities + `medline[sb]`) |
| Web of Science | `data_source/wos/guide.md` | `WOS_STARTER_API_KEY` set (env or skill `.env`) → Starter API; else manual RIS export from webofscience.com — always selectable |
| Embase | `data_source/embase/guide.md` | `ELSEVIER_API_KEY` set (env or skill `.env`, + Embase API entitlement) → API; else manual RIS export from embase.com — always selectable |
| Scopus | `data_source/scopus/guide.md` | `SCOPUS_API_KEY` env var set |
| Web Search | `data_source/web/guide.md` | fallback only, always available |

Store the selection as `resource_paths` in `search_state.json`.

**API keys** live in this skill's own `skills/literature-search/.env` (gitignored; copy
`.env.example`). `scripts/cli.py` loads it at startup, and a real environment variable of the same
name always wins. Paste bare keys only: Elsevier's portal displays `API Key <hex>`, and keeping
the label makes every call 401.

## Phase — Search

Both modes now show the same two things before searching, in one confirmation gate — the exact
query/queries to run **and** the inclusion/exclusion criteria that will drive the Screen phase's
accept/reject decision later. Showing criteria here (not just at Screen) means the user is agreeing
up front to what "accepted" is going to mean, not discovering it paper-by-paper.

**Structured-backend mode:**

```bash
LE find '<PubMed query>' --store "$STORE" --config "$CFG" --retmax 25 --focus rwd \
  [--embase-query '<Embase query>'] [--wos-query '<WoS query>']
```

`--embase-query`/`--wos-query` are optional, in each database's own syntax (the per-source table
under Standalone mode below). `LE find` runs them through this skill's `cli.py search` (keys from this
skill's `.env`), merges duplicates by PMID/DOI, and screens and gates every record the same way.
Each extra database fails open: its result JSON's `source_errors` names a skipped database and why.

Show, before running it — as a **clause-by-clause breakdown**, by default, never something the user
has to ask for (a real dry run only got a breakdown on its second attempt, after the user
interrupted to request one — make it the first thing shown, not a fallback):
1. Each named clause of each query (PubMed, plus Embase/WoS if given) separately (e.g. `design`, `topic`, `date_range`, `pub_types`,
   `excluded_pub_types` — whichever apply), built to encode the confirmed publication-type filters
   (RCT / systematic review / meta-analysis — see the per-source table under Standalone mode below,
   and say explicitly when one is instead left to the relevance judge because it was folded into
   the criteria rather than the query), the confirmed study year period and
   study type alongside P/I/C/O (e.g. a `("2022"[dp] : "2026"[dp])` date-range clause and a
   study-type/publication-type clause; `LE find`'s own query-construction conventions govern the
   exact syntax). Give a one-line rationale on any clause that's deliberately broad or narrow — say
   what could be missed or over-included and why (e.g. "topic clause has no drug-class anchor —
   narrowing risked missing papers naming only a specific agent, e.g. a named drug, instead of the
   class term"). Then show the full concatenated query.
2. Which PICO facets the query does/doesn't encode, **and which confirmed inclusion/exclusion
   criteria are intentionally not encoded in the query at all** — say so explicitly, don't leave it
   implicit, when a criterion (e.g. a specific intervention-class requirement) is deliberately left
   for the relevance judge to enforce at screening instead of narrowing retrieval.
3. The retrieval knobs (`--focus`/`--retmax`/date window).
4. **The inclusion/exclusion criteria** persisted in this phase's `Protocol` (`LE find`'s relevance
   judge reads these from the store's persisted intent — this is confirmation, not a second input).

Treat this as iterative, not one-shot: if the user asks to narrow/broaden/adjust a clause, redraft
just that clause and re-present the full breakdown before running. Get an explicit OK before
searching. `LE find` handles retrieval, dedup, the relevance judge, and the citation gate internally
— nothing further is needed from this skill in this mode.

**Standalone mode:** for each source in `resource_paths`, open its guide (table above), generate 3
queries (narrow/broad/data-source styles — see any guide for the exact per-source syntax) as **named
clauses** (e.g. `design`/`topic`/`date_range`/`excluded_pub_types` — whichever apply to that
source), not a single opaque string. Every query must incorporate the confirmed study year period
and study type using that source's own year/publication-type filter syntax (each guide documents
its own — e.g. PubMed's `[dp]` date range and `[pt]` publication-type tags, Embase's
`[{year1}-{year2}]/py` and `/it` index-term filter, WoS's `PY=(...)` and `DT=(...)`, Scopus's
`PUBYEAR > ...` and `DOCTYPE(...)`).

**Build each clause from an explicit, editable keyword list per component** — population,
intervention, comparator, outcome, study design, data source type, study type — rather than from
the prose fields directly, and show those lists to the user before showing the assembled query, so
a wrong term is fixed at the keyword level instead of by hand-patching Boolean syntax. **A
component with no keywords contributes no clause at all** (the keep-blank mechanism). The drafts
are a starting point the user edits: present them as editable text, accept a hand-rewritten query
as final for that source, and record what you ran — this is exactly what the web form's editable
keyword rows and per-source query box do, and standalone mode should behave the same way.

**Encode the confirmed publication-type filters too**, as their own `pub_types` clause — the same
three the web form exposes, in each source's own syntax (this table is what
`protocol_ui_template.html`'s builder uses, so a hand-built standalone query and a form-built one
come out the same):

| | RCT | Systematic review | Meta-analysis |
|---|---|---|---|
| PubMed / MEDLINE | `randomized controlled trial[pt]` | `systematic review[pt]` | `meta-analysis[pt]` |
| Embase | `'randomized controlled trial'/it` | `'systematic review'/it` | `'meta analysis'/it` |
| Web of Science | `TS=("randomized controlled trial" OR "randomised controlled trial")` | `TS=("systematic review")` | `TS=("meta-analysis" OR "meta analysis")` |
| Scopus | `TITLE-ABS-KEY("randomized controlled trial")` | `TITLE-ABS-KEY("systematic review")` | `TITLE-ABS-KEY("meta-analysis")` |

Neither WoS nor Scopus has an RCT document type, which is why those two fall back to topic search
rather than `DT=`/`DOCTYPE()`. *Include only* ORs the chosen types into a required clause;
*Exclude* ORs them into a `NOT (...)` clause. One trap to avoid: Embase/WoS/Scopus already exclude
reviews in their baseline `excluded_pub_types` clause (`'review'/it`, `DT=(... OR Review)`,
`DOCTYPE(... OR re)`), so when a review type is set to *Include only* you must **drop that baseline
token** for that source — otherwise the query requires and forbids the same thing and returns
nothing.

Present, per source, grouped, by default — never something the user has to ask for:
- Each query's clause breakdown, with a one-line rationale on any clause that's deliberately broad
  or narrow (state the miss-risk or over-inclusion-risk explicitly, e.g. "no drug-class anchor —
  would miss papers naming only a specific agent").
- Which confirmed inclusion/exclusion criteria are intentionally **not** encoded in the query and
  are left to the standalone LLM screener to enforce instead — say so explicitly.
- **The confirmed inclusion/exclusion criteria list itself** — shown here, not only restated later
  at Screen.

Get one per-source human review/edit gate before running any of them. Treat it as iterative: if the
user asks to narrow/broaden/adjust a clause, redraft just that clause and re-present the full
breakdown. Write approved queries to `queries_by_source[{source}]` (a list of `{round, style, text}`)
**and** append them to a flat top-level `queries` array (all queries across all sources, no
grouping) — the flat list is kept for a downstream re-search phase that iterates queries without
caring which source they came from.

Once approved, execute each approved query with `lit_search`'s CLI (`scripts/cli.py`) rather than
the raw curl/jq in each guide — the guides remain the syntax reference, this is the execution layer:

```bash
# pubmed / medline / web / embase / wos / scopus — one query-based command
python scripts/cli.py search --source <source> --query '<query text>' \
  --output "{source}_q{round}.json" --round {round}
# embase / wos: exit code 2 = AUTH_FAIL (no key / invalid / not entitled) — switch to the export
#               exit code 1 = QUERY_ERROR (API rejected the syntax) — fix the clause, rerun

# Embase / WoS without API access — parse a manual RIS export instead
python scripts/cli.py embase-parse --input embase_export.ris --output embase_manual.json
python scripts/cli.py wos-parse    --input savedrecs.ris     --output wos_manual.json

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
python scripts/cli.py dedup --records *_q*.json *_manual.json --output all_records_dedup.json --state search_state.json
```

This writes `all_records_dedup.json`, a sibling `*_flagged.json` (the fuzzy-title matches to surface
for review — never auto-discarded), and updates `search_state.json`'s
`phase_counts.retrieved`/`deduped`/`retrieved_by_source` in place.

## Phase — Screen

Both modes accept or reject a paper based on the **inclusion/exclusion criteria confirmed during
Protocol** — not a raw PICO-field-match heuristic. (Standalone mode used to route on how closely
`extracted_I`/`extracted_O` resembled the PICO; that ranking is gone, folded into per-criterion
`inclusion_met`/`exclusion_triggered` checks instead — see `lit_search/screen.py`.)

**Structured-backend mode:** screening already happened inside `LE find` (dual-reviewer +
tiebreaker judge, fail-open on judge outage; citation gate, fail-closed on unverifiable
identifiers), evaluated against the inclusion/exclusion criteria persisted with this run's intent.
Present results by reading the store, not re-deriving:
- Accepted: `$STORE/studies/*.json` — title + `relevance.confidence` + `verification.status`.
- Rejected: `$STORE/_rejected/*.json` — title + `relevance.reason`.
- Queued (citation gate couldn't verify): `$STORE/_queue/*.json` — title + `verification.note`.

**Standalone mode:**

1. Fill missing abstracts:
   ```bash
   python scripts/cli.py backfill-abstracts --records all_records_dedup.json [--ncbi-api-key <key>]
   ```
   This rewrites the file in place, filling abstracts from PubMed by PMID, or else by DOI lookup.
   It's **required when WoS ran through the API** (the Starter API returns no abstracts) and useful
   after RIS imports. Records still unresolved stay `abstract: null` and go straight to human
   review. CrossRef is not consulted.
2. Run, pointing at the `protocol.json` written during Protocol:
   ```bash
   python scripts/cli.py screen --records all_records_dedup.json --results screening_results.jsonl \
     --protocol-file protocol.json --exclude-keywords "<comma-separated>" \
     --api-key <key> --model <model>
   ```
   This calls `lit_search.screen.screen_record` per record (the LLM prompt lists the confirmed
   inclusion/exclusion criteria and asks for a per-criterion `inclusion_met`/`exclusion_triggered`
   verdict, not just a bare decision; the exact routing rule lives in `lit_search/screen.py`, not
   restated here — see its docstring: preprint sources and any record still missing an abstract
   route to `exclude`/`pending` without an LLM call; high-confidence "all inclusion criteria met and
   no exclusion criterion triggered" auto-includes; high-confidence "any exclusion criterion
   triggered" auto-excludes; everything else — mixed signals, low confidence, or an LLM/network
   outage — surfaces to human review). It appends each new record to `screening_results.jsonl` in
   the shape:
   `{paper_id, title, abstract, source, round, llm_decision, llm_confidence, llm_reasoning, inclusion_met, exclusion_triggered, extracted_objective, extracted_P, extracted_I, extracted_C, extracted_O, extracted_DS, possible_keywords, human_decision: null, human_override: false, final_decision: "include"|"exclude"|"pending", comment: null, timestamp}`
   — extracted PICO fields are still returned for the human-review comparison table below, but no
   longer drive the auto-routing decision themselves.
3. Human review gate: for each `final_decision: "pending"` record, present title/authors/year/journal,
   a criteria checklist (`inclusion_met`/`exclusion_triggered` against the confirmed
   inclusion/exclusion list — this is what the accept/reject choice should actually be judged
   against), a PICO comparison table (your PICO vs. extracted PICO, informational), the full
   abstract, a keyword-match table, and the LLM's reasoning. Ask Include/Exclude. If
   `possible_keywords` is non-empty (or an include keyword matched in an excluded paper), also offer
   to update `refined_include_keywords`/`refined_exclude_keywords`. Update the record's
   `human_decision`, `human_override`, `final_decision`, `comment`, `timestamp` in place
   (`lit_search.state` has no helper for this in-place human-decision rewrite yet — read the JSONL,
   mutate the matching record, write it back with `lit_search.state.rewrite_screening_results`).
4. Update `phase_counts.auto_include`/`auto_exclude`/`human_reviewed`/`included`.

**Resume (standalone mode):** `cli.py screen` already does this — it reads `screening_results.jsonl`
for already-seen `paper_id`s via `lit_search.state.seen_paper_ids` and skips them, so re-running the
same command after a stop is safe.

## Output contract

Every run — either mode — produces the same **logical** result: each paper is `include`, `exclude`,
or `pending`, with a reason traceable to the confirmed inclusion/exclusion criteria. The two modes
still persist that result in their own native storage (do not change either shape without updating
every consumer), but this skill's own end-of-phase presentation must render **both** into one common
table so the union is real at the point the user (or a downstream skill) actually reads it, not just
a shared vocabulary that lives in two incompatible files:

| | Storage | Per-paper fields |
|---|---|---|
| Structured-backend mode | `$STORE/studies/*.json` (accepted), `$STORE/_rejected/*.json`, `$STORE/_queue/*.json` — unchanged from living-evidence's existing store format; living-evidence's own Phase 2 (extract) reads these directly | title, `relevance.confidence`/`relevance.reason`, `verification.status`/`verification.note` |
| Standalone mode | `screening_results.jsonl` filtered to `final_decision != "pending"` — unchanged from `tte-paper-search`'s existing schema; any downstream layer that already consumes that file needs no changes | title, `final_decision`, `llm_reasoning`, `inclusion_met`, `exclusion_triggered` |

When presenting results to the user at the end of Phase — Screen (either mode), normalize both
shapes into one common table: `{title, decision, reason}` at minimum, where `reason` is the
citation-gate/relevance-judge reason (structured-backend) or the criteria checklist +
`llm_reasoning` (standalone) — so a user switching between a structured-backend project and a
standalone one sees the same kind of summary, not a different shape entirely.

## Error handling

- **Ambiguous backend** (config present but `citation_verify_cmd` unset/broken): fail open into
  standalone mode with an explicit warning — do not silently run structured-backend mode against a
  non-functional gate.
- **Per-source adapter unavailable** (no Paperclip auth, missing API key): mark that source
  unavailable in the resource-path selection step; never fail the whole run over one missing
  source. Embase and WoS are the exception: with no key they're still available through their
  manual RIS export. If `cli.py search --source embase|wos` exits 2 (`AUTH_FAIL`) mid-run, offer
  that export rather than dropping the source silently, and don't retry the API.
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
