# Interactive In-Session Review — Design

> **Status (2026-06-21):** Design approved. NOT yet implemented. Adds a second input path to the existing review overlay so a reviewer can validate flagged claims turn-by-turn inside Claude Code (the `living-evidence` skill), instead of the browser export→reimport round-trip.

**Goal:** Let the user review flagged claims interactively in-session — Claude surfaces each claim with its evidence, the user gives a verdict (approve/reject/flag, optionally with an inline field correction), and the verdict is written to `reviews/<slug>.json` immediately. The browser review UI stays as a parallel input to the same overlay.

**Why now:** A refresh of glp1-cancer left 64 flagged claims. The browser UI (a) shows no study title/grouping, so a 25-claim single-study cluster ("Bucket A") is invisible as a cluster, and (b) requires an export-download-reimport round-trip. In-session review fixes both: study title travels with every claim, clusters are grouped, and verdicts persist incrementally (surviving interruption/compaction).

## Decisions (locked in brainstorming 2026-06-21)

1. **Pacing = tiered.** A `correctness` tier first (the `extraction_check` mismatch/unsupported failures), reviewed one claim at a time; then `groups` (remaining flagged claims clustered by study), reviewed with one batch verdict per group plus per-claim override.
2. **Verdicts + corrections.** Accept `approve`/`reject`/`flag` AND inline field corrections (written as `field_corrections` in the overlay, parsed by the existing `parse_correction`). Same power as the browser.
3. **Durability = incremental.** Each claim/group verdict is written to `reviews/<slug>.json` as it is captured, via a new merge-safe `reviews record` command. `review-queue` skips already-recorded entries, so a session resumes where it left off.
4. **Architecture = repo owns data, skill owns presentation (Approach A).** Two thin tested CLI commands (`review-queue`, `reviews record`); the `living-evidence` skill orchestrates pacing and presentation. No change to the overlay format, `overlay.py`, or `import_reviews`. Browser path untouched.

## Architecture

```
review-queue ──reads──> claims/*.json + studies/*.json + reviews/<slug>.json
             ──emits──> ordered queue JSON (tiers → groups → evidence bundles; recorded entries skipped)
                              │
         living-evidence skill walks it (tiered pacing), captures verdicts in chat
                              │
reviews record <ck> <verdict> ──merge-writes──> reviews/<slug>.json   (per claim/group, resume-safe)
                              │
         overlay.py applies at read time (already built) — no re-extract needed
```

Three units, each one responsibility:
- **`tools/review/queue.py: build_queue(store_dir, slug)`** — pure function: rank + group + bundle + skip-recorded. Returns a dict. Testable with fixture claims.
- **`tools/review/reviews_io.py: record_review(...)`** — single-entry merge writer; reuses `parse_correction` and the same merge logic as `import_reviews`. Added next to its sibling.
- **CLI `review-queue` / `reviews record`** — argparse wrappers, one JSON out each.

## Components

### `tools/review/queue.py: build_queue(store_dir, slug) -> dict`

Reads all `claims/*.json`, the `studies/*.json` (titles + links), and `reviews/<slug>.json` (recorded set). Emits:

```json
{
  "slug": "glp1-cancer",
  "counts": {"flagged": 64, "recorded": 0, "remaining": 64},
  "tiers": [
    {"tier": "correctness", "label": "Extraction-check failures",
     "items": [ {bundle}, ... ]},
    {"tier": "groups", "label": "Flag clusters",
     "groups": [
       {"group_key": "study:s_77150b420d",
        "study_title": "Comprehensive drug safety assessment of SGLT2i/GLP-1...",
        "shared_reasons": ["comparator","finding","frame", "..."],
        "items": [ {bundle}, ... ]}
     ]}
  ]
}
```

**Ranking/grouping rules (pure, deterministic):**
- **Tier `correctness`** = claims whose `extraction_check.status ∈ {mismatch, unsupported}`. Listed individually, `mismatch` before `unsupported`, then by `content_key` for stable order.
- **Tier `groups`** = remaining flagged claims (`needs_review` true and not in the correctness tier), grouped by `study_id`. A study-group's `shared_reasons` = the intersection of `review_reasons` across all its claims. Single-claim studies fall into one catch-all group `group_key="misc"`. Groups ordered largest-first (so the biggest cluster surfaces first); `misc` last.
- **Skip-recorded:** any claim whose `content_key` already has an entry in `reviews/<slug>.json["claims"]` is excluded. `counts.recorded` = number skipped; `counts.remaining` = emitted; `counts.flagged` = total flagged before skipping.

**Bundle (per claim)** = `_claim_payload(c)` (reused from `generate.py`) **+** `review_reasons`, `extraction_check` (status + note + source quote, when present), `study_id`, `study_title`, `links`. Everything needed to verdict without opening another file.

### `tools/review/reviews_io.py: record_review(store_dir, slug, content_key, verdict, *, kind="claim", note="", corrections=None) -> dict`

- `corrections` = `{path: raw_string}`; each `raw_string` runs through the existing `parse_correction` → structured `{value, ci, note}`.
- Merges one entry into `reviews/<slug>.json` under the `claims` (or `studies`) section, using the same merge as `import_reviews` (single key; never clobbers siblings). Creates the file/section if absent.
- Entry shape: `{"verdict": verdict, "note": note}` plus `"field_corrections": {...}` when corrections given. Omits empty `note`/`field_corrections` to match the existing overlay shape.
- `verdict ∈ {approve, reject, flag}`; `kind ∈ {claim, study}`. Unknown content_key (not present in `claims/` for `kind=claim`, or no `studies/` match for `kind=study`) → raises a `ValueError` the CLI turns into `{"error": ...}` with no write.
- Returns the post-write rollup (reuse `overlay.py`'s rollup counter, or recompute: approved/rejected/flagged/corrected counts over the overlay).

### Shared bundle helpers (DRY)

`queue.py` imports `_claim_payload`, `_facet`, `study_content_key`, `_links` from `generate.py` (no cycle: `generate.py` does not import `queue.py`). If the import reads awkwardly, lift the four helpers into a small `tools/review/payload.py` that both import; either is acceptable — pick at implementation time, do not duplicate the bodies.

## CLI (`tools/schema/cli.py`)

Two subcommands, one JSON object each:

```bash
LE review-queue --store "$STORE"
# -> the queue dict above. Read-only.

LE reviews record --store "$STORE" <content_key> <verdict> \
   [--kind claim|study] [--note "..."] [--correct "finding.value=2.50 ci 0.49-12.86 — Table 3"]
# --correct repeatable: each is "path=raw"; the part after the first '=' runs through parse_correction.
# -> {"recorded": <content_key>, "rollup": {"approved":N,"rejected":N,"flagged":N,"corrected":N,...}}
```

- `reviews record` slots under the existing `reviews` subparser, beside `reviews import`.
- `--correct` splits on the **first** `=` only (paths have no `=`; raw values may). Missing `=` → `{"error": "..."}` before any write.
- stdout is one JSON object; errors are `{"error": "..."}` (existing convention).

## Skill orchestration (`living-evidence` SKILL.md, Phase 3)

New interactive mode, added as a Phase 3 table row + a short loop contract:

| User says | Skill does |
|---|---|
| "review in session / let's review the claims here / interactive review" | `LE review-queue` → walk tiers per the loop below |

Loop (presentation contract; pacing per decision 1):
1. **Phase 1 — correctness tier, one at a time.** For each item: show study title + link, outcome + finding, and the `extraction_check` source quote against the claim's assertion (full content per CLAUDE.md review rule). Ask verdict. On answer → `LE reviews record <ck> <verdict> [--note ...] [--correct ...]`. Next item.
2. **Phase 2+ — groups, batch.** Show group header (study title + shared_reasons + claim count), list each claim's finding compactly, ask **one** verdict for the group with override syntax (e.g. "approve all except reject #3, #7"). Expand any claim's full evidence on request. Apply the batch verdict by looping `reviews record` over the group's content_keys, substituting overrides.
3. After each claim/group: show the running rollup returned by `record`.
4. End: `LE status` → review rollup + `next:` line.

## Data flow

`review-queue` (read) → chat verdicts → `reviews record` (write per item) → `overlay.py` applies at next read / re-extract. No re-extract needed to see effects; reviews re-attach by `content_key`. The browser export→`reviews import` path still works in parallel against the same overlay and the same merge.

## Error handling

- **No `state.json` / empty `claims/`** → `review-queue` returns `{"error": "..."}`; skill surfaces verbatim.
- **No flagged claims** → `counts.remaining=0`, empty tiers; skill reports "nothing to review."
- **Unknown `content_key` on `record`** → `{"error": "content_key not found"}`, no write.
- **Bad `--correct` syntax** (no `=`) → `{"error": ...}` before any write. The value half always parses (`parse_correction` degrades a number-free string to `{note: ...}`, never throws).
- **Corrupt overlay JSON** → surface, do not overwrite (same as `import_reviews`).
- **Missing study file for a claim's `study_id`** → bundle still emits with `study_title=null`, `links=[]` (fail-soft; a claim is reviewable without its study record).
- Writes are merge-only; `record` never clobbers unrelated entries.

## Testing (TDD, offline, fixture store)

1. `build_queue` ranks correctness tier first, `mismatch` before `unsupported`.
2. `build_queue` groups remaining by study; `shared_reasons` = intersection; groups largest-first, `misc` last.
3. `build_queue` skips claims already in the overlay; `counts` (flagged/recorded/remaining) correct.
4. Bundle carries `study_title` + `links` + `extraction_check` + `review_reasons`.
5. Singleton-study claims land in the `misc` group.
6. `record_review` writes one claim entry, merge-safe (siblings untouched); rollup correct.
7. `record_review` with `corrections` runs `parse_correction` → structured `field_corrections`.
8. `record_review` unknown content_key → `ValueError`/error, no write.
9. `record_review` `kind="study"` → writes to the `studies` section.
10. CLI `review-queue` and `reviews record` each emit one JSON; error paths return `{"error":...}`.
11. Round-trip: `record` → `overlay.py` apply → claim reflects the verdict (reuse existing overlay test helpers).

## Out of scope (YAGNI)

- Undo/edit-recorded as a distinct op — re-recording a content_key overwrites it (merge handles it).
- A TUI / progress bar.
- Pulling fresh full-text into the bundle — stored quotes + the verify `source:` note suffice; the user can ask Claude to fetch on demand.
- Concurrent-session locking (solo user).

## Reused interfaces

`_claim_payload`/`_facet`/`study_content_key`/`_links` (from `generate.py`); `parse_correction` and the merge logic (from `reviews_io.py`); the rollup counter (from `overlay.py`); the CLI subparser pattern and `reviews` subcommand group (from `tools/schema/cli.py`); the overlay read-time applier (`overlay.py`). No schema change; no ledger phase; no new dependency.
