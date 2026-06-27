---
tags: ["development", "glp1", "evidence-synthesis", "human-review", "design", "y2026"]
created: 2026-06-15
status: development
title: Living Evidence — Human-Review Overlay + Validation UI (design)
---

## Summary

Design for **B**: a persistent human-review layer for the living-evidence store plus a browser validation UI. Human verification decisions (verdicts, field corrections, notes) currently get wiped by every `re-find` / `re-extract`, because re-runs regenerate node IDs from scratch. This design makes human judgment a **separate, non-destructive overlay** keyed by **content identity** (not node ID), so decisions survive regeneration, and adds a **static, templated HTML** for claim-vs-evidence review whose marks export to a file the pipeline ingests. The user drives everything through the `/living-evidence` skill via natural-language intent; the skill maps keywords to CLI commands and always situates the user in the workflow.

**Status (2026-06-15):** design approved in `/brainstorming`; ready for `/writing-plans`. Builds on the P2 EXTRACT MVP (claims at outcome×population×intervention grain; store nodes are JSON; full text persisted as raw JATS XML).

## Update Log

| Date | Update / Decision |
|------|-------------------|
| 2026-06-15 | Design approved: content-identity overlay (Q1=A), verdict+field-correction+note (Q2=1, review is claim-vs-evidence), non-destructive overlay (Q3=1), static-HTML-export feedback (Q4=1), templated HTML (not LLM-generated), skill-driven intent orchestration, links to source paper. |

## Problem

Verification decisions are ephemeral. Observed three times in one session: a find-time scope drop (news item), and twice a claim flag/correction (tirzepatide subgroup OR) — each silently discarded by the next re-run. Re-runs regenerate `study_id`/`claim_id` (hashes of labels that the LLM rewords), so anything bound to a node ID orphans. Without a durable layer, human review cannot be trusted or accumulated.

## Architecture

Three thin pieces, each one job; store nodes stay 100% machine-generated, humans only ever write the overlay.

```
store/                          reviews/<slug>.json          review-<slug>.html
 ├ studies/*.json   ──read──►   (overlay: human decisions    (generated from a COMMITTED
 ├ claims/*.json                 keyed by CONTENT identity)    template + embedded data)
 └ fulltext/*.xml                       ▲                              │
        ▲                               │                       mark in browser
   re-find/re-extract              ingest exported  ◄── Export ───────┘
   regenerate nodes freely         reviews file
        │                               │
        └─── read/report APPLIES overlay (verdict marks node; correction overrides value)
```

1. **`review-ui` (generate)** — CLI reads store + fulltext, splices store JSON into a single `<script id="data">` placeholder in a committed static template, writes `review-<slug>.html`. No model at generation time → layout/CSS/JS never drift; iterating the UI = editing the committed template (a normal code diff). Same discipline as `build_native.py` for slides.
2. **`reviews/<slug>.json` overlay** — the only place human input lives; keyed by content identity.
3. **apply-at-read** — `tools/review/overlay.py` applier that `status`/`read`/report consult; `reviews/` is never touched by re-runs.

## Content identity (survives re-runs)

- **Study key** = `pmid:<id>` (fallback `doi:<id>`).
- **Claim key** = `sha1(study_key | norm(outcome) | norm(intervention) | norm(comparator))` — the claim grain minus the volatile study hash, from normalized labels so minor wording drift still re-attaches. Stamped on each claim at write time as `content_key` so UI + overlay share it.
- `norm()` = lowercase, collapse whitespace, strip punctuation.

## Overlay schema — `reviews/<slug>.json`

```json
{
  "studies": {
    "pmid:42175743": { "verdict": "reject", "note": "news item, not research",
                       "reviewer": "JB", "reviewed_at": "2026-06-15" }
  },
  "claims": {
    "<claim_content_key>": {
      "verdict": "flag",
      "field_corrections": {
        "finding.value": { "value": 2.50, "ci": [0.49, 12.86],
                           "note": "per Table 3 GRADE", "reviewer": "JB" }
      },
      "note": "tirzepatide subgroup",
      "reviewed_at": "2026-06-15"
    }
  }
}
```

`verdict ∈ {approve, reject, flag}`. `field_corrections`: dotted-path → corrected value + note.

## Apply semantics (read-time, `tools/review/overlay.py`)

- **verdict `reject`** → node excluded (study drops from accepted view; claim drops from synthesis). File stays on disk; overlay decides.
- **verdict `flag`** → `needs_review=true` + note.
- **`field_corrections`** → override extracted value at read; stamp `human-corrected`; clear the machine `needs_review` for that field unless verdict is `flag`.
- **survival** → re-find/re-extract regenerate nodes; overlay re-attaches by content key automatically, no re-marking.
- **stale detection** → an overlay entry whose content key matches no current node is reported `stale` in `status` (decision lost its anchor — surfaced, never silently dropped).

## CLI surface

- `living-evidence review-ui --store <store>` → writes `review-<slug>.html` (embeds studies, claims w/ `content_key` + fields + per-field quotes, each study's rendered full text + raw table rows, and source links).
- `living-evidence reviews import <file> --store <store>` → merges the browser export into `reviews/<slug>.json` by content key (merge, never clobber; re-import updates).
- `living-evidence status` → review rollup `approved / rejected / flagged / corrected / stale`.
- Ledger gains a `review` phase (after `extract`) so `next_action` advances find→screen→extract→review.

## Skill orchestration (intent, not flags)

The user drives via `/living-evidence` with keywords; the skill maps them to commands and always leads with the current phase.

| User says | Skill runs | Then |
|---|---|---|
| "review / validate / check the claims / open the UI" | `review-ui` | "Generated `review-<slug>.html` — open, mark, Export, hand me the file" |
| (hands back exported file / "here's my review") | `reviews import` | report applied: N approved/rejected/corrected, M stale |
| "where are we / status" | `status` | phase table + review rollup + next action |
| "re-extract / re-run" | `extract` | reminds: reviews re-attach automatically (overlay) |

## HTML UI (claim-vs-evidence)

Static template + embedded data + vanilla JS; no deps, no server.

- Header: slug, phase, counts, filters (all/flagged/corrected/by-study/by-tier), search, **Export**.
- Per study row: title, tier, **source links** (PubMed `pubmed.ncbi.nlm.nih.gov/<pmid>`, DOI `doi.org/<doi>`, PMC full text + PMC PDF when OA `ncbi.nlm.nih.gov/pmc/articles/PMC<pmcid>`), study verdict (keep/reject) + note.
- Per claim: two panels — **left** = extracted fields (P/I/C/O facets, finding, estimand, data_asset) each with its verbatim quote + confidence; **right** = the study's rendered full text + table rows (searchable), the claim's quotes auto-highlighted; figures → "open in PMC/PubMed" link.
- Per field: `[✎]` inline edit → new value + note → a `field_correction`.
- Per claim: verdict radio (approve/reject/flag) + note.
- Autosave to `localStorage` (refresh-safe); **Export** → `reviews-<slug>.json`.
- `pmcid` stored on the study (`identifiers.pmcid`, stamped when PMC resolves) so PMC/PDF links can be built.

## Components (each independently testable)

- `tools/review/identity.py` — `study_content_key`, `claim_content_key`, `norm`.
- `tools/review/overlay.py` — load `reviews/<slug>.json`; `apply_to_study`, `apply_to_claim`; stale detection; rollup counts.
- `tools/review/template.html` — committed static template (single `<script id="data">` placeholder).
- `tools/review/generate.py` — read store → embed JSON → write `review-<slug>.html`.
- `tools/review/reviews_io.py` — merge-import an export file into the overlay.
- CLI: `review-ui`, `reviews import`; `status` rollup; ledger `review` phase.
- Extract: stamp `content_key` on claims, `identifiers.pmcid` on studies.

## Testing

- Content keys: pmid/doi study key; claim key stable under label-wording drift; same claim across two extractions → same key.
- Overlay apply: reject→excluded; flag→needs_review; correction→value overridden + `human-corrected`; missing key→`stale`; **survival**: regenerate claim with new `claim_id`, overlay still applies by content key.
- Reviews merge: new merges, re-import updates, never clobbers.
- review-ui: template+data → valid HTML; embeds claims/quotes/fulltext/links; committed template static (structure assertion so layout can't drift).
- CLI + ledger: `review` phase recorded; `status` rollup; `next_action` advances.
- Skill: keyword→command mapping documented in SKILL.md (example-verified).

## Out of scope (YAGNI)

- Live review server (chose static HTML + export).
- Multi-user / concurrent review (single reviewer; `reviewer` field is a label).
- Editing the store nodes directly (overlay only).
- Auto-resolving figure images (link out to source).

## Dependencies / context

Builds on: P2 EXTRACT MVP; JSON store; raw-XML full text + `jats_to_text` table rendering. Relates to roadmap item #1 (comprehensive extraction-verification judge — would auto-catch table-vs-finding mismatches the human now catches) and task A (study-type-aware extractor).
