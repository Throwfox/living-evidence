---
name: living-evidence
description: Front door to the GLP-1 Living Evidence Synthesis system. Use to run a living evidence-synthesis workflow — clarify research intent (PICOS + inclusion/exclusion), search and screen literature (PubMed + ClinicalTrials.gov with LLM relevance judging and citation verification), and track workflow state across phases. Trigger on "living evidence", "/living-evidence", "run an evidence synthesis", "screen GLP-1 literature", "find and screen papers into the evidence store", or "where are we in the evidence workflow".
version: 0.2.0
created: 2026-06-14
updated: 2026-06-19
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

## Phase 0 — Intent (clarify, then persist)

Goal: turn a vague topic into a structured screening protocol the judge can apply consistently. Interview the user **one component at a time** (do not dump all questions at once).

1. **Slug + store.** Agree a `<slug>`; set `STORE="$REPO/stores/<slug>"`. If `state.json` does not exist yet, you will `init` it in step 5.
2. **PICOS, one question per turn:**
   - Population — who/what? (For the GLP-1 prototype default: *patients with cancer, OR general population for cancer-risk studies* — the **Union** boundary. Confirm or narrow.)
   - Intervention — GLP-1 receptor agonist (any agent), unless the user narrows.
   - Comparator — any/none, or a specific comparator.
   - Outcome — for the GLP-1 prototype default: **any outcome** (cancer-specific AND non-cancer: cardiovascular, surgical, mortality, QoL). Confirm or narrow.
   - Study design — human studies (RCT, cohort, case-control, registry); include/exclude preclinical.

   The rubric behind these questions (what "specific enough" means per component, and how to sharpen a generic population) lives in one place — [`agent/prompts/picos.py`](../../src/living_evidence/agent/prompts/picos.py) (`PICOS_CRITERIA`) — so the interview and the AI-assist below share it.

   **AI-assist (optional, when a PICOS answer stays vague).** If the user's wording is a bare generic ("patients", "any drug", "outcomes"), get concrete suggestions + clarifying questions instead of guessing:
   ```bash
   LE intent-refine --store "$STORE" --config "$CFG" --from /tmp/le-draft.json   # or omit --from to refine the store's persisted protocol
   ```
   It prints `{vague_fields, clarifying_questions, suggestions, llm, note}` and is **read-only** — it never changes the protocol. Present the `clarifying_questions` and each `suggestions.<field>` (e.g. population → "adults with type 2 diabetes or obesity eligible for GLP-1 RA therapy"), let the user accept/adjust, then persist the chosen wording via `intent` in step 5. `vague_fields` is a deterministic offline pre-check; the richer `suggestions`/`clarifying_questions` need `openrouter_api_key` — with no key (or on outage) it **fails open**, returning just the vagueness flags plus a `note` (tell the user the LLM assist is off).
3. **Inclusion / exclusion criteria** — turn the PICOS into a few numbered, checkable rules (e.g. inclusion: "human study of a GLP-1 RA reporting any outcome in a cancer-relevant population"; exclusion: "non-GLP-1 intervention", "non-human/preclinical only").
4. **Author the `scope_string`.** YOU (the host) compose a rich, multi-criterion paragraph from the confirmed PICOS + criteria — this is what the relevance judge screens against. Make the population and outcome boundaries explicit (a one-line scope silently picks one boundary; spell out the Union when that is the intent).
5. **Confirm, then persist.** Show the user the full protocol (PICOS + criteria + scope_string) and get an explicit OK (lit-search style — confirm before searching). Then:
   ```bash
   mkdir -p "$STORE"
   LE init "$STORE" --query "<short topic query>"   # only if state.json does not exist yet
   cat > /tmp/le-protocol.json <<'JSON'
   { "research_question": "...", "picos": {"population":"...","intervention":"GLP-1 RA","comparator":"...","outcome":"...","study_design":"..."},
     "inclusion": ["...","..."], "exclusion": ["...","..."], "scope_string": "<the rich paragraph you authored>" }
   JSON
   LE intent --store "$STORE" --from /tmp/le-protocol.json
   ```
   `intent` echoes `{version, scope_string}`. A re-edit later bumps the version and archives the prior (lineage preserved).

## Phase 1 — Find + Screen

Run the pipeline (search → dedup → relevance judge → citation gate → store). The relevance scope comes from the protocol automatically — but note it drives the **judge**, not the PubMed retrieval string (see the decomposition below); pass `--retmax` to size the batch.

> **Design focus (default RWD).** FIND screens to real-world-data observational studies by default (`--focus rwd`): interventional trials (RCTs), meta-analyses, and systematic reviews are excluded before judging, and the ClinicalTrials.gov trial stream is not fetched. Tell the user this at the start of FIND. To widen, pass `--focus all` (or set `design_screen.focus: "all"` in config.json) — that re-admits RCTs/synthesis and fetches trials. An explicit `design_screen.excluded_tiers` list overrides the preset entirely.

### Show the query — and decompose it — before searching

Mirror the `tte-paper-search` protocol gate (show the query + a PICO block, let the user review before running). Pull the structured pieces from `LE status --store "$STORE" --format json` (`.query`, `.protocol.picos`, `.protocol.inclusion`/`.exclusion`) and present the search as **three parts**, then get an explicit OK (lit-search style — confirm before searching):

1. **Query → PubMed (verbatim).** For `find`, the **positional `<query>` you pass IS the esearch term**, sent to PubMed as-is; the protocol scope does *not* alter what is retrieved. Show the exact string. Caveat: PubMed applies server-side Automatic Term Mapping, so the effective search is broader than the literal words. (On `refresh` the term instead comes from `state.query` — set at `init` — else the `scope_string`, plus a per-source date watermark.)

2. **PICO parts — what the relevance judge screens on** (from `protocol.picos`). Annotate which query words map to each facet; mark the facets the free-text query leaves implicit:

   | Facet | Protocol PICOS | Present in the query string? |
   |---|---|---|
   | Population | `picos.population` | e.g. implicit / a named cohort |
   | Intervention | `picos.intervention` | e.g. "GLP-1 receptor agonist" |
   | Comparator | `picos.comparator` | usually implicit |
   | Outcome | `picos.outcome` | e.g. "cancer" |
   | Study design | `picos.study_design` | via `--focus`, not the string |

3. **Other parts — retrieval + screening knobs (not PICO).**
   - **Design focus** — `--focus rwd` (default) vs `--focus all` (re-admits RCTs/synthesis, fetches CT.gov).
   - **How many records** — every record PubMed has for the search. Run `--dry-run` first and show the user the count and cost; `--retmax N` screens at most N and reports how many it left out.
   - **Date window** — none on the first `find`; `refresh` adds a per-source watermark (`mindate`).
   - **Sources** — PubMed (+ ClinicalTrials.gov when focus = all).
   - **Screening criteria** — the protocol `inclusion`/`exclusion` rules (applied by the judge, fail-open), distinct from the retrieval string above.

```bash
LE find "<query>" --store "$STORE" --config "$CFG" --focus rwd --dry-run   # count + cost; confirm, then run without --dry-run
# "<query>" is the literal PubMed esearch term (part 1 above), NOT the PICOS scope.
```

- This prints `{"accepted","queued","rejected","total","trials"}` and updates the ledger.
- **Delegation:** the relevance judge runs in the repo's OpenRouter backend — a **dual-reviewer + tiebreaker** judge (two reviewers from different model families + a more-capable tiebreaker on disagreement), configured by the `relevance_judge` block in `config.json` (`reviewer_a_model`/`reviewer_b_model`/`tiebreaker_model`/`tiebreaker_enabled`; per-key fallback to the lit-search trio). You do NOT screen papers in your own context. If `openrouter_api_key` is absent, `find` runs with judging disabled (nothing is rejected) — tell the user the judge is off.
- **Present results for review** (read the store, do not re-derive):
  - Accepted: list `$STORE/studies/*.json` — show title + `relevance.confidence` + `verification.status`.
  - Rejected: list `$STORE/_rejected/*.json` — show title + `relevance.reason` (this is the "why off-topic" the user verifies).
  - Queued: list `$STORE/_queue/*.json` — citation gate could not verify (e.g. NCT-only); show title + `verification.note`.
  - Read one record as JSON with `LE read "$STORE/studies/<id>.json"` when the user wants detail. Always include the PubMed/DOI link when presenting a paper for verification.
  - To validate EXTRACTED claims against source evidence, use Phase 3 — Review (`review-ui`), not ad-hoc reading.
- **Adjust + re-run:** if the user changes criteria, re-author the protocol and `LE intent ...` again (version bumps), then re-run `find`. Store writes are idempotent — re-runs merge, they do not duplicate. Log the change with `decide`.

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

- Incremental `find` uses per-source watermarks (only papers newer than the last run). Re-extraction triggers on no-claims / stale-schema / abstract→full-text upgrade / `--force`. Analysis stages (normalize→…→dashboard) re-run after.
- The orchestrator hard-stops on a find/extract failure (the chain can't proceed) and soft-collects analysis-stage failures (reported, non-fatal). Reviews re-attach by content key — only `stale` entries need attention.
- Present the per-phase summary + the new dashboard. This is the steady-state command once a project is established.

## Error handling

- **Command prints `{"error": ...}`** → surface it verbatim; do not retry blindly. Common: "no state.json … run `init` first" (run Phase 0 step 5), "corrupt state.json" (stop, tell the user), "citation_verify_cmd not set" (config is incomplete).
- **No `openrouter_api_key`** → `find` runs with the relevance judge disabled; warn the user that nothing will be screened out.
- **Network / adapter failure** → the relevance judge is fail-OPEN (a study is kept and marked unjudged on judge outage), and the citation gate is fail-CLOSED (unverifiable → `_queue/`). Report counts honestly.

## Delegation & layering (why this skill is thin)

This skill is the orchestrator only. Search adapters, dedup, the relevance judge, the extractor + verification judge, the field normalizer (+ BioPortal grounding), the canonical-question rollup, the mismatch map, the headline-fidelity audit, the dashboard builder, the citation gate, and the state ledger all live in the tested repo (`tools/` + the swappable OpenRouter `agent/` backend). The skill's job is intent, sequencing, presentation, and state — nothing it does should require logic the CLI doesn't already own. This is what makes it swappable for a standalone agent later: that agent drives the same `init`/`intent`/`status`/`decide`/`find`/`extract`/`normalize`/`canonicalize`/`mismatch`/`fidelity`/`dashboard`/`refresh`/`review-ui` commands against the same `state.json`.
