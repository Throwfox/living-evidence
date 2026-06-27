# Text-Facet Field Corrections — Design

> **Status (2026-06-21):** Design approved in discussion. NOT yet implemented. Second of the two specs split out during the live glp1-cancer review (the first was the study-type ontology). Extends the human-review correction mechanism so a reviewer can **relabel a text facet** (e.g. `outcome.label` "enrichment" → "decreased") as a structured correction that overwrites the field, carries lineage, and triggers re-normalization — instead of being swallowed as a free-text note.

**Goal:** Let a reviewer correct any text-valued facet/finding field through the existing `field_corrections` overlay, with the correction (a) overwriting the field on read, (b) preserving the extractor's original value as lineage, and (c) invalidating the stale canonical `code` so the next `normalize` re-codes from the corrected label.

**Why now:** During the live glp1-cancer review, the CD8+ thyroid claim's `outcome.label` was wrong and needed relabeling to the verbatim the evidence states ("decreased"), then re-normalized, with the extractor's original kept as lineage. The current mechanism cannot do this: `parse_correction` returns `{note: <string>}` for any non-numeric correction, and `apply_to_claim` only `_set_path`s for `value`/`ci` keys — so a text relabel lands as an appended `review_reason`, never overwriting the field and never reaching the canonical code. This spec closes that gap.

## Decisions (locked in discussion 2026-06-21)

1. **Any text leaf, typed at apply-time from the model (Approach chosen: A).** A correction path may target any string-valued leaf (`outcome.label`, `intervention.label`, `comparator.label`, `population.label`, `finding.direction`, `finding.effect`, `*.level`). The applier resolves the field's pydantic annotation at the dotted path; `str`/`str | None` → text target, `float`/`float | None` → numeric target. The `Claim` model is the single source of type truth — no enumerated whitelist to maintain.
2. **Overlay-durable + projection onto pristine (Approach A, not B or C).** The relabel lives durably in the overlay (survives re-extract). Synthesis (`normalize`/`canonicalize`/`mismatch`) reads pristine nodes, so a projection step writes the corrected text onto the pristine facet and clears the affected code; `normalize` re-codes every labelled facet from its label unconditionally, so it picks up the corrected label, and the clear additionally protects the fail-open path (see Wiring). Synthesis stages are left untouched. (Approach B — make `normalize` overlay-aware — was rejected for leaving pristine `label`/`code` inconsistent and only `normalize` overlay-aware; Approach C — codes in overlay, every synthesis reader overlay-aware — rejected as over-engineered.)
3. **Projection folded into `normalize`, not a separate stage.** `run_normalize` calls `project_corrections(store)` as its first step, so projection can never desync from coding and `refresh`'s stage list is unchanged. No standalone `apply-corrections` CLI (YAGNI; add later if a manual projection is ever wanted).
4. **Lineage lives in the overlay.** The overlay entry records `was` (the pristine value captured at correction time) alongside `text` (the correction). Pristine is re-derived each refresh; the overlay is the permanent record of "human changed X to Y."

## Architecture

Three layers change; the synthesis chain does not.

- **Parse layer** (`tools/review/reviews_io.py`): `parse_correction` emits a `text` candidate in addition to the existing `value`/`ci`/`note`. `record_verdict` and `import_reviews` stamp `was` for text targets.
- **Read-time apply layer** (`tools/review/overlay.py`): `apply_to_claim` gains a text branch — overwrites the field, nulls the in-memory facet `code` for a `*.label` relabel, records a `'was' → 'text'` reason. Presentation readers (review-ui, dashboard, `read`) show the correction immediately.
- **Projection layer** (`tools/review/project.py`, new): `project_corrections(store)` writes corrected text onto pristine nodes and clears the affected facet code/`code_status`. Called at the front of `run_normalize`.

### Correction shape

```json
"field_corrections": {
  "outcome.label": {"text": "decreased", "was": "enrichment", "note": "per Fig 2B"},
  "finding.value": {"value": 2.50, "ci": [0.49, 12.86], "note": "Table 3"}
}
```

- `text` — the corrected string (text targets only).
- `was` — pristine value captured at record time; the lineage anchor (text targets only).
- `value`/`ci` — numeric corrections, unchanged.
- `note` — free-text rationale.

## Parse: `parse_correction(raw) -> {value?, ci?, text?, note?}`

- `text` = the head (raw minus a trailing ` — note`), set whenever the head is non-empty.
- `value`/`ci` = numeric parse of the head, exactly as today.
- `note` = the tail after the ` — `/` – `/` — ` separator.
- The **applier**, not the parser, decides text-vs-numeric by field type. So `"decreased — per Fig 2B"` → `{text:"decreased", note:"per Fig 2B"}`; `"2.50 ci 0.49-12.86 — Table 3"` → `{value:2.50, ci:[0.49,12.86], text:"2.50 ci 0.49-12.86", note:"Table 3"}` where the junk `text` is ignored because `finding.value` is a numeric field.

## Apply-time typing: `_field_is_text(model_cls, dotted_path) -> bool`

Resolves the pydantic field annotation at the dotted path (`head` field on the `Claim`, then `tail` field on that field's type). Returns:
- `True` when the resolved annotation is `str` or `str | None`.
- `False` when it is `float` or `float | None`, or when the path does not resolve to a field (unknown/typo path → note-only, never crash).

Lives next to `_set_path` in `overlay.py`; a sibling `_get_path(obj, dotted)` reads the current value (used by `record_verdict`/`import_reviews` to stamp `was`).

## Read-time apply (`apply_to_claim`)

For each `path, corr` in `field_corrections`:
- **Numeric branch (unchanged):** `value` key → `_set_path`; `ci` key on a dotted path → set sibling `.ci`.
- **Text branch (new):** when `_field_is_text(Claim, path)` and `corr` has `text`: `_set_path(updated, path, corr["text"])`; if `path` ends in `.label`, set that facet's `code` to `None` on the in-memory copy (so a pre-`normalize` read shows no stale code); append reason `human-corrected {path}: '{was}' → '{text}' — {note}` (trailing separators stripped when `note` empty).
- **Note-only fallback (unchanged):** no applicable typed value → append `human note on {path} — {note}`.

The verdict handling (approve/reject/flag) below the corrections loop is unchanged.

## Projection: `project_corrections(store) -> dict`

New module `tools/review/project.py`. Offline, deterministic, idempotent.

1. Load the slug's overlay (`Overlay.load(reviews_path(store, slug))`). The slug is derived from the store directory name, as `review-ui`/`reviews import` already do.
2. For each pristine `c_*.json` whose `content_key` matches an overlay claim entry:
   - For each `path, corr` where `_field_is_text(Claim, path)` is true and `corr` has `text`: `_set_path(claim, path, corr["text"])`.
   - If `path` ends in `.label` and that facet's `code` is not `None`: set `facet.code = None` and `claim.code_status = None`.
   - `write_node` the claim back only if a field actually changed.
3. Return `{claims_projected, fields_relabeled, codes_cleared}`.

Skips claims with no matching overlay entry and corrections whose path is unknown or numeric. A single unreadable/unwritable claim file is skipped with a counted warning, never aborting the batch (matches `normalize`'s per-claim resilience).

## Wiring into `run_normalize`

`run_normalize(store, ...)` calls `project_corrections(store)` as its first step, before the existing coding loop. The coding loop calls `_resolve_code(facet.label, ...)` **unconditionally** for every labelled facet (`normalize_run.py:82`), so it always re-codes from the corrected label and overwrites `facet.code`; `code_status` is recomputed at line 140 as today. Clearing the relabeled facet's `code` in projection is therefore not what triggers the normal re-code — it serves two purposes: it keeps the pristine node self-consistent (label and code agree), and, crucially, it guards the **fail-open** path: the only `if facet.code:` check (`normalize_run.py:86`) lives in the normalizer-unreachable branch and *keeps* a prior code. Without the clear, a re-code run that hits an unreachable normalizer would silently preserve the stale "enrichment" code; with the clear, that run flags the facet uncoded for human review instead. No normalize logic changes. `canonicalize` and `mismatch` continue to read pristine `c_*.json` — now carrying the corrected label and freshly-derived code — with no code change. `refresh`'s stage list is unchanged (projection rides inside `normalize`).

## Lineage

- **Overlay** is the permanent record: `was` → `text` per relabeled path. Survives re-extract (overlay is never regenerated by the pipeline).
- **Pristine** is re-derived every refresh: `extract` regenerates the node (extractor's original label returns), then `run_normalize` → `project_corrections` re-applies the relabel and clears the code, then re-codes. So pristine always converges to the corrected label + corrected code.
- `was` is "what the human saw when they corrected it" — recorded once at correction time, not refreshed if a later extract changes the extractor's original.

## Error handling

- **Unknown/typo path** → `_field_is_text` returns `False` → note-only, no `_set_path`, no crash.
- **Stale correction** (re-extract changed the claim's `content_key`) → existing staleness mechanism: projection skips it, `Overlay.rollup` counts it `stale`.
- **Idempotency** → projection re-sets identical text (no-op write skipped) and only clears a code when a stale one is present; safe across repeated `normalize`/`refresh` runs.
- No network, no LLM anywhere in this feature.

## Testing (TDD, offline fixtures)

1. `parse_correction("decreased — per Fig 2B")` → `{text:"decreased", note:"per Fig 2B"}`; `"2.50 ci 0.49-12.86 — Table 3"` → has `value`/`ci`/`note`; bare `"decreased"` → `{text:"decreased"}`.
2. `_field_is_text(Claim, "outcome.label")` True; `"finding.value"` False; `"finding.direction"` True; `"outcome.lable"` (typo) False.
3. `record_verdict` with a text correction stamps `was` from the pristine facet value; a numeric correction stamps no `was`.
4. `apply_to_claim` text branch: overwrites `outcome.label`, nulls the in-memory `outcome.code`, appends the `'enrichment' → 'decreased'` reason; numeric corrections behave exactly as before.
5. `project_corrections`: writes the corrected label to the pristine node, clears that facet's `code` and `code_status`; a `finding.direction` relabel clears no code; second run is a no-op.
6. Integration: pristine facet `label="enrichment", code="C_enr"` + overlay relabel to `"decreased"` → `run_normalize` projects → re-codes from `"decreased"` → `facet.code` becomes the decreased code, `code_status` recomputed; overlay `was="enrichment"` preserved.
7. Unknown-path correction → note-only, no crash, no `_set_path`.

## Out of scope (YAGNI / deferred)

- Standalone `apply-corrections` CLI / ledger phase — projection rides inside `normalize`; add a manual command only if a use emerges.
- Refreshing `was` when a later extract changes the extractor's original label — `was` is recorded once at correction time.
- Correcting structured numeric `ci` on a text field, or vice versa — disallowed by the apply-time type check.
- A review-UI control for entering relabels — the browser export already round-trips `field_corrections`; the UI surface is a later, separate change.
- Relabeling a canonical `code` field directly (e.g. `outcome.code`): `_field_is_text` admits any `str | None` leaf, so a `*.code` correction would type-check, but it is unintended and inert in practice — `*.code` does not end in `.label` (no clear), and `normalize` re-codes that facet from its label every run, overwriting any hand-set code. Reviewers relabel `*.label`, not `*.code`.

## Reused interfaces

`parse_correction` / `_normalize_corrections` / `record_verdict` / `import_reviews` in `tools/review/reviews_io.py`; `_set_path` + the new `_get_path`/`_field_is_text` and `apply_to_claim` in `tools/review/overlay.py`; `Overlay.load`/`rollup` and `content_key` re-attachment; `read_node`/`write_node` from `tools/schema/mdio.py`; the `Claim`/`Facet`/`Finding` models (no schema change); `run_normalize`'s unconditional `_resolve_code` coding loop (`normalize_run.py:82`) and its fail-open keep-prior-code branch (`normalize_run.py:86`). No new dependency, no schema change.
