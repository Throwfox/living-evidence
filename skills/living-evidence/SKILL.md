---
name: living-evidence
description: Front door to the GLP-1 Living Evidence Synthesis system. Use to run a living evidence-synthesis workflow — clarify research intent (PICOS + inclusion/exclusion), search and screen literature (PubMed + ClinicalTrials.gov, plus optional Embase and Web of Science, with LLM relevance judging and citation verification), and track workflow state across phases. Trigger on "living evidence", "/living-evidence", "run an evidence synthesis", "screen GLP-1 literature", "find and screen papers into the evidence store", or "where are we in the evidence workflow".
version: 0.3.0
created: 2026-06-14
updated: 2026-10-05
---

# Living Evidence — Front-Door Orchestrator

## Overview

This skill is the **front door** to the GLP-1 Living Evidence Synthesis system. It is a *host orchestrator*: it clarifies the user's research intent, runs the pipeline, and tracks workflow state — but it delegates per-paper intelligence (relevance judging, claim extraction, canonical coding) to the repo's OpenRouter backend. It owns no business logic; every action is a call to the tested repo CLI.

It is the current incarnation of the system's `agent/` layer. A standalone agent can later replace this skill by driving the same CLI commands and the same `state.json`.

**Phases (full pipeline, all built):** Phase 0 Intent → Phase 1 Find+Screen → Phase 2 Extract → Phase 3 Review → Phase 4 Synthesize (normalize → canonicalize → mismatch → fidelity → dashboard) → Phase 5 Refresh (living/incremental). At any point, report **where we are / what's next** from the ledger (`status`). The user usually drives one phase per turn; never run the whole chain unprompted — confirm before each costly phase (find/extract make live API calls).

## Setup (run once per session, before any command)

The pipeline lives in a standalone repo; this skill shells its CLI through the repo's venv. Establish these shell variables first:

```bash
REPO="$HOME/workspace/living-evidence"
PY="$REPO/.venv/bin/python"
CFG="$REPO/config.json"
LE() { "$PY" -m living_evidence.tools.schema.cli "$@"; }
```

- Verify availability: `LE --help` should list `init intent intent-refine status decide find extract normalize canonicalize mismatch fidelity dashboard refresh review-ui review-queue reviews crosswalk`.
- A **store** is one project's data directory: `STORE="$REPO/stores/<slug>"` where `<slug>` is a hyphenated topic name (e.g. `glp1-cancer`). All commands take `--store "$STORE"`.
- Always pass `--config "$CFG"` to `find` (it carries the NCBI key, the citation gate, and the OpenRouter judge model). The state commands (`init`/`intent`/`status`/`decide`) do not need `--config`.
- Every command prints one JSON object (status also supports `--format text`). Parse it; surface errors to the user verbatim.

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

**Databases — PubMed always, Embase and Web of Science optional.** `LE find` always searches PubMed
(+ ClinicalTrials.gov unless `--focus rwd`). It also searches Embase and/or Web of Science when given a
query **in that database's own syntax**:

```bash
LE find '<PubMed query>' --store "$STORE" --config "$CFG" --retmax 25 --focus rwd \
  --embase-query '<Embase query>' \
  --wos-query 'TS=(...) AND PY=(2022-2026) NOT DT=(Editorial OR Letter OR "Meeting Abstract" OR Review)'
```

- Take each query from the protocol form's per-source drafts, and show the user all of them in the
  clause-by-clause breakdown before running. Quote queries with single quotes: WoS queries contain
  double quotes. The web Protocol save keeps **every** source's query: PubMed's in `state.json`
  `query`, MEDLINE/Embase/WoS/Scopus in `source_queries`. The web Find page fills its PubMed, Embase
  and WoS boxes from them, and lists MEDLINE (already covered by PubMed) and Scopus (no Find search
  yet) read-only.
- Export in the web form runs "Generate Query Drafts with AI" first whenever a component would
  still use raw field text. Drafts built from raw PICO sentences match nothing (whole sentences
  become exact phrases), so never hand `LE find` a query whose `[tiab]` phrases are sentences — regenerate
  it.
- Keys live in `skills/literature-search/.env` (`ELSEVIER_API_KEY` [+ `ELSEVIER_INSTTOKEN`],
  `WOS_STARTER_API_KEY`); `config.json` needs `literature_search_home`. `LE find` shells out to
  literature-search's `cli.py search` for these two and backfills WoS abstracts from PubMed.
- Papers found in several databases merge into one study by PMID/DOI, and every record goes through the
  same design screen, relevance judge and citation gate. An Embase/WoS-only paper with no PMID or DOI
  can't be verified, so it lands in `_queue/` (gate is fail-closed).
- **Each extra database fails open.** The output JSON carries `sources` (records per database, before
  merging) and, when one failed, `source_errors` (e.g. `AUTH_FAIL (embase): …` or
  `QUERY_ERROR (wos): …`). The rest of the search still ran. Report every `source_errors` entry to the
  user verbatim. A `QUERY_ERROR` means fix that query clause; an `AUTH_FAIL` means a missing, rejected
  or unentitled key (don't retry).
- `LE refresh` (Phase 5) still searches PubMed only.

**Web form for the PICOS interview.** `literature-search` can generate a fillable web page instead
of (or after) the conversational interview — a self-contained `protocol-<slug>.html` with a PICO/
study-type/study-period form and a live preview of the inclusion/exclusion criteria and per-source
query drafts:

```bash
python skills/literature-search/scripts/cli.py protocol-ui --slug "<slug>" --output-dir "$STORE" \
  --mode structured-backend --shell-brand "Living Evidence"
```

`--shell-brand` additionally writes `$STORE/search-<slug>.html` — a small living-evidence-branded
page whose body is just an `<iframe>` embedding `protocol-<slug>.html`. **Always auto-open the
shell**, not the raw form (`open "$STORE/search-<slug>.html"`) — the same "don't make the user open
it themselves" convention this skill already uses for `review-ui` and `dashboard.html` below. This is
what "living-evidence's web experience" means for Phase 0/1: it doesn't have its own bespoke intent
form, it surfaces `literature-search`'s inside its own page via iframe. Tell the user the
GLP-1-specific defaults above before they fill it in (the form has no knowledge of them). Once they
export `protocol-<slug>.json` and hand it back:

```bash
python skills/literature-search/scripts/cli.py protocol-save --input <exported.json> --slug "<slug>" \
  --output-dir "$STORE" --mode structured-backend
LE intent --store "$STORE" --from "$STORE/le-protocol.json"
```

Still recap the imported protocol and get one explicit confirmation before running `LE intent` —
same confirm-before-persist rule `literature-search` itself follows.

## Coordinate — where are we / what's next

Any time the user asks where things stand:

```bash
LE status --store "$STORE" --format text
```

Report the phase table, counts, recent decisions, and the `next:` line (the single recommended action). Use JSON (`--format json`) when you need to reason over the structure.

Record material choices (intent boundary changes, manual include/exclude calls, scope edits) so the ledger is an audit trail:

```bash
LE decide --store "$STORE" "broadened population to the union boundary" --actor user
```

## Phase 2 — Extract (claims from accepted studies)

EXTRACT is built. When the user wants to extract, run:

```bash
LE extract --store "$STORE" --config "$CFG"
```

- For each accepted study it resolves full text (a file the user dropped in `$STORE/fulltext/<study_id>.{xml,txt,md}`, else PMC open-access XML), runs the dual-extractor + judge backend, and writes `Claim` nodes (grain = one outcome × population × intervention) to `$STORE/claims/`, linked from each study.
- It prints `{studies_extracted, claims, flagged_claims, needs_fulltext, pmc_errors}`. **Paywalled studies (`needs_fulltext`)** are NOT abstract-extracted — present the list with PubMed/DOI links and ask the user to download PDFs one by one (the /lit-extract convention; convert to text into `$STORE/fulltext/<study_id>.txt`). **`pmc_errors`** are transient throttles — just re-run `extract`.
- Extraction delegates to the repo's OpenRouter backend (`extract` config block). Do NOT extract in your own context.

## Phase 3 — Review (human validation of extracted claims)

The user drives by intent; map keywords to CLI calls and ALWAYS open with the current phase (from `status`). Decisions persist in a content-keyed overlay (`$STORE/reviews/<slug>.json`) applied at read time — re-find/re-extract NEVER wipe them.

| User says | Run | Then tell the user |
|---|---|---|
| "review in session / let's review the claims here / interactive review / drive the review" | `LE review-queue --store "$STORE"` then walk the tiers (loop below) | present each item with its evidence; capture the verdict; `LE reviews record …` per claim/group; show the running rollup |
| "only review the main outcomes / skip the subgroups" | `LE review-queue --store "$STORE" --outcomes main` | same loop, but subgroup/sensitivity sub-results are dropped from the tiers and the `flagged` count (roles derived at read time; `--outcomes` tokens as in Phase 4) |
| "review / validate / check the claims / open the UI" | `LE review-ui --store "$STORE"` then **auto-open it**: `open "$STORE/review-<slug>.html"` | "Opened `review-<slug>.html` in your browser — mark each claim against the evidence panel, click **Export**, and hand me the downloaded `reviews-<slug>.json`." (Always auto-open; don't make the user open it.) |
| (hands back the exported file, or "import my review") | `LE reviews import <file> --store "$STORE"` | report `imported` + `rollup` (approved/rejected/flagged/corrected/stale); call out any `stale` entries (a prior decision lost its anchor — extraction reworded it). |
| "where are we / status" | `LE status --store "$STORE" --format text` | show the phase table incl. the `review:` rollup + the `next:` line. |
| "re-extract / re-run" | `LE extract …` | remind: reviews re-attach automatically by content key; only `stale` entries need attention. |

**Interactive review loop (in-session; pacing = tiered).** `review-queue` returns `{counts, tiers:[correctness, groups]}`; every item carries its study title, links, finding, `review_reasons`, and `extraction_check`. Drive it:

1. **Tier 1 — `correctness` (one claim at a time).** These are extraction-check mismatch/unsupported failures. For each item show the study title + link, the claim's outcome + finding, and the `extraction_check` note/source against the claim's assertion (full content per the review rule). Ask the verdict. On answer: `LE reviews record --store "$STORE" <content_key> <approve|reject|flag> [--note "…"] [--correct "finding.value=2.50 ci 0.49-12.86 — Table 3"]`. Then the next item.
2. **Tier 2 — `groups` (batch per study).** For each group show the header (study title + `shared_reasons` + claim count), then list each claim's finding compactly. Ask **one** verdict for the whole group, accepting overrides ("approve all except reject #3, #7"). Expand any claim's full evidence on request. Apply by looping `reviews record` over the group's content_keys, substituting overrides.
3. After each claim/group, show the running `rollup` returned by `reviews record`.
4. Resume-safe: `review-queue` skips already-recorded claims, so a re-run continues where you left off. End with `LE status --store "$STORE" --format text` (review rollup + `next:`).

Corrections write `field_corrections` (parsed by the same `parse_correction` as the browser export); `overlay.py` applies them at read time. The browser `review-ui` path regenerates the HTML from a committed static template (deterministic — never hand-author it) and its export→`reviews import` still works against the same overlay. Both paths mark verdicts (approve/reject/flag) and inline corrections that override the extracted value on every subsequent read.

## Phase 4 — Synthesize (code, roll up, compare, audit, render)

Turns reviewed claims into the navigable synthesis. Run in order; each is one CLI call delegating to the tested backend. Confirm before `normalize` (LLM calls for unmatched labels).

```bash
LE normalize     --store "$STORE" --config "$CFG" --bioportal   # canonical codes on claim facets
LE canonicalize  --store "$STORE"                                # roll coded claims into CanonicalQuestions
LE mismatch      --store "$STORE"                                # cross-study distance map + same-question clusters
LE fidelity      --store "$STORE" --config "$CFG"                # headline (title+abstract) vs full-text overclaim audit
LE dashboard     --store "$STORE"                                # build the self-contained dashboard.html
```

- **`normalize`** assigns canonical codes to the 4 PICO facets (+ confounders/data-source lists). `--bioportal` grounds codes in verified BioPortal ontology ids (crosswalk overlap) BEFORE the LLM fallback — deterministic, never invents ids; needs `bioportal_api_key` in config (without it, `--bioportal` degrades to LLM-only with a warning). Prints counts incl. `bioportal_grounded`/`crosswalk_backfilled`. Unmatched labels get LLM-proposed **provisional** vocab entries — promote them in the review UI. (One-time/bulk crosswalk backfill of the whole vocab: `LE crosswalk --config "$CFG"`.)
- **`canonicalize`** groups coded claims into `CanonicalQuestion` nodes keyed on codes (label-based claim grain is unchanged). `--hierarchical` adds the broader/narrower roll-up view.
  - **Outcome focus (`--outcomes`).** Pass `--outcomes main` (= `primary,secondary`) to synthesize only the study-designated primary/secondary outcomes and **drop subgroup and sensitivity sub-results**; the accepted tokens are `primary,secondary,subgroup,sensitivity`, `main`, or `all` (default = all). The role is *derived at read time* from stored extractor signals (`outcome.is_primary`; a claim whose outcome/population names a declared `rwe.subgroup_analyses`/`sensitivity_analyses` stratum) — no re-extraction. Because `mismatch` and `dashboard` read the questions `canonicalize` writes, the focus **propagates to them automatically**; re-running `canonicalize` without `--outcomes` restores the full set. Tell the user when a focus is active (the dashboard reflects the filtered set, not all claims).
- **`mismatch`** writes `mismatch/map.json`: pairwise translational-distance across questions + connected-component clusters of same-question studies + per-cluster finding comparison with a numbers-derived agreement verdict (concordant/conflicting/mixed). This is the "crux" surface. `--threshold` tunes clustering (default 0.25).
- **`fidelity`** decomposes each study's title+abstract headline and maps each assertion to its full-text claims, verdict per assertion (supported / overclaim / unsupported / caveat_omitted); study rollup = worst. Surfaces "read the abstract, miss the caveats."
- **`dashboard`** emits a single self-contained `$STORE/dashboard.html` (inline CSS/JS, no network) — 4 tabs (Clusters / Questions / Distance matrix / Fidelity). **Auto-open it:** `open "$STORE/dashboard.html"`.

Each phase prints one JSON summary and records a ledger phase; surface the counts. `status` shows the chain progress.

## Phase 5 — Refresh (living / incremental)

Re-run the whole pipeline incrementally to keep the synthesis living (new papers since the last run; re-extract only what changed):

```bash
LE refresh --store "$STORE" --config "$CFG"            # incremental: find new → extract changed → … → dashboard
LE refresh --store "$STORE" --config "$CFG" --full     # force a full re-run of every phase
```

- Incremental `find` uses per-source watermarks (only papers newer than the last run). It searches PubMed (+ ClinicalTrials.gov) only — Embase/WoS are not part of refresh yet; re-run `LE find` with `--embase-query`/`--wos-query` to update those. Re-extraction triggers on no-claims / stale-schema / abstract→full-text upgrade / `--force`. Analysis stages (normalize→…→dashboard) re-run after.
- The orchestrator hard-stops on a find/extract failure (the chain can't proceed) and soft-collects analysis-stage failures (reported, non-fatal). Reviews re-attach by content key — only `stale` entries need attention.
- Present the per-phase summary + the new dashboard. This is the steady-state command once a project is established.

## Error handling

- **Command prints `{"error": ...}`** → surface it verbatim; do not retry blindly. Common: "no state.json … run `init` first" (run Phase 0 step 5), "corrupt state.json" (stop, tell the user), "citation_verify_cmd not set" (config is incomplete).
- **No `openrouter_api_key`** → `find` runs with the relevance judge disabled; warn the user that nothing will be screened out.
- **Network / adapter failure** → the relevance judge is fail-OPEN (a study is kept and marked unjudged on judge outage), and the citation gate is fail-CLOSED (unverifiable → `_queue/`). Report counts honestly.
- **`source_errors` in a find result** → an optional database (Embase/WoS) was skipped while the rest of the search ran. Surface each message verbatim and say which databases the results actually came from (`sources`).

## Delegation & layering (why this skill is thin)

This skill is the orchestrator only. Search adapters, dedup, the relevance judge, the extractor + verification judge, the field normalizer (+ BioPortal grounding), the canonical-question rollup, the mismatch map, the headline-fidelity audit, the dashboard builder, the citation gate, and the state ledger all live in the tested repo (`tools/` + the swappable OpenRouter `agent/` backend). The skill's job is intent, sequencing, presentation, and state — nothing it does should require logic the CLI doesn't already own. This is what makes it swappable for a standalone agent later: that agent drives the same `init`/`intent`/`status`/`decide`/`find`/`extract`/`normalize`/`canonicalize`/`mismatch`/`fidelity`/`dashboard`/`refresh`/`review-ui` commands against the same `state.json`.
