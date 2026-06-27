# Review-UI Normalization Transparency + Vocab Promotion — Design

> **Status (2026-06-21):** Design approved in discussion (Codex design review folded in). NOT yet implemented. Makes normalization **visible and verifiable** in the human-review UI, and turns the "promote a provisional vocab entry" workflow (long described in the living-evidence skill but never built) into a guarded, auditable action.

**Goal:** In the review UI, (1) show each facet's canonical code as a chip with its `status` and a link to the grounding ontology class when crosswalked; (2) let a reviewer find any claim across all studies; (3) browse the normalized vocab in a helper panel; (4) prevent accidental mis-edits of normalized codes by locking validated/grounded codes and routing provisional-code changes through an explicit, auditable **vocab promotion** (`LE vocab promote`) that writes back to the central vocab, after which `normalize` re-codes every affected claim.

**Why now:** During the live glp1-cancer review the reviewer could not tell which codes were ontology-grounded vs provisional local slugs, could not link out to verify a code, could not locate a claim across the 14 studies (search is per-study), and the only code control was a free-text input whose `field_corrections[*.code]` export is **inert** (`normalize` re-codes from the *label* every run and overwrites it — see `normalize_run.py:82`). The UI presented a meaningful-looking control that silently no-ops.

## Decisions (locked in discussion 2026-06-21)

1. **Codes are editable-but-guarded.** Validated and grounded (non-empty `crosswalk`) codes are **locked** (read-only chip). Only `provisional` codes are mutable.
2. **A provisional-code change is a vocab promotion, not a per-claim correction.** It edits the central `./vocab/<dim>.json` entry (shared by every claim using that label), not one claim's `.code`.
3. **One combined spec** covering the read transparency AND the promotion write path.
4. **Editable scope on a provisional entry:** promote `provisional → validated`, edit the display `label`, or `merge_into` an existing same-dimension code. **No hand-typed crosswalk IDs** — grounding stays with the BioPortal crosswalk tool (verified-or-None preserved).
5. **Write path = Approach B:** a dedicated `LE vocab promote <file>` CLI applies edits to the central vocab and records a `vocab_promote` ledger phase; `reviews import` stays claim-only. The two blast radii stay separate.
6. **Promotion is gated** (Codex Critical 1): `vocab promote` is **dry-run by default** — it prints the vocab diff plus every impacted claim/store across the repo, and writes only with `--apply`, snapshotting each touched `./vocab/<dim>.json` to a timestamped backup first.

## Architecture

Same two layers as the rest of the repo — `tools/` (framework-agnostic Python) and the static `template.html` (all UI). **No `agent/`/LLM anywhere**; everything here is deterministic and offline.

- **Payload enrichment** (`tools/review/generate.py`): load central vocab, attach `code_meta` to each facet, embed a lean `vocab` block.
- **Read UI** (`tools/review/template.html`): code chips (status badge + ontology links), a cross-study claim locator, `study_id` display, a vocab helper panel, an `esc()` escaping helper.
- **Write UI** (`template.html`): export a separate `vocab-edits-<slug>.json`; stop emitting per-claim `.code` corrections.
- **Applier + CLI** (`tools/normalize/promote.py`, `tools/schema/cli.py`): `apply_vocab_edits` + `vocab promote` (dry-run/`--apply`) + `vocab_promote` ledger phase.
- **Propagation correctness** (`tools/canonical/rollup.py`, `tools/pipeline/normalize_run.py`): clean-rebuild canonical questions; harden the fail-open keep-prior-code branch.

## Section 1 — Payload enrichment + code chips

### `generate.py`
- Load central vocab once via `Vocab.load(dim)` for the four PICO facet dimensions (`populations/interventions/comparators/outcomes`). Build `code → {label, status, crosswalk}` per dimension.
- `_facet(f, dim)` gains a `code_meta` field: when `f.code` resolves in that dimension's vocab, `code_meta = {"status": entry.status, "crosswalk": entry.crosswalk}`; otherwise `code_meta = None` (uncoded, or code absent from vocab — never crash). The dimension is known at each call site (`population→populations`, etc.).
- Embed a lean `vocab` block in the payload: `{dimension: [{code, label, status, crosswalk}]}`. Only those four fields (Codex Minor 2 — no definitions/hierarchy/synonyms). Feeds the helper panel and the merge-into picker.

### Template — code chip (replaces the editable `codeInput`)
A facet's code renders as a non-input chip whose form depends on `code_meta`:
- **Grounded** (`crosswalk` has ≥1 non-null id): locked chip → the code text + one link per crosswalk system. A resolver map (template JS) builds URLs: BioPortal (`https://bioportal.bioontology.org/ontologies/<ONT>/?p=classes&conceptid=<id>`) for `NCIT/SNOMEDCT/MSH/MESH/MEDDRA/ICD10CM`; RxNav (`https://mor.nlm.nih.gov/RxNav/search?searchBy=RXCUI&searchTerm=<id>`) for `RXNORM`; WHOCC (`https://www.whocc.no/atc_ddd_index/?code=<id>`) for `ATC`. A system absent from the resolver map renders as plain `system:id` text — **never a fabricated link**.
- **Validated, no crosswalk:** locked chip + `✓ validated` badge, no link.
- **Provisional:** chip + `⚠ provisional` badge + a **promote** affordance (Section 3).
- **Uncoded** (`code_meta == null`): muted `(uncoded)` — not promotable (the *label* is unmapped; the fix is a relabel via the text-facet-corrections feature, not a code edit).

## Section 2 — Cross-study locator + vocab helper panel

### Cross-study claim locator (template)
- The header search becomes a **global** locator (today it filters only the current study's evidence text). Input scans every study's claims across intervention/comparator/population/outcome labels + codes + finding + quotes, and shows a results dropdown: `Study N · <short title> — Claim M: <intervention → outcome>`.
- Selecting a result navigates to that study and scrolls to the claim. **Anchor on `claim_id`** (unique per claim node), **not** `content_key` (Codex Important 4 — `content_key` is null when `study_key` is missing and collides on duplicate same-study PICO). Each claim block gets `id="claim-<claim_id>"`.
- `study_id` is rendered (small mono) in the study header and on each result row, so a claim is always traceable to its study.
- The existing in-study evidence filter is **replaced** by this global locator (one search affordance, not two).

### Vocab helper panel (template)
- A collapsible panel toggled from the header, listing vocab **by dimension**: each row `label · code · status badge · ontology link(s)`, filterable by text.
- Read-only for validated/grounded entries; provisional rows carry the same promote affordance as the inline chip.
- Doubles as the **merge-into picker** source: promoting a provisional entry via "merge into existing" picks the target from this same-dimension list.

## Section 3 — Vocab-promotion write path

### Export (template)
- "Export reviews" stays claim-only (verdicts, notes, finding-value corrections, label relabels). The per-claim `.code` input and its `field_corrections[*.code]` emission are **removed from the UI** (Codex Important 5: stop *emitting* new `.code` corrections — but downstream import/overlay support for old exports is **retained**, see Propagation/back-compat).
- A second artifact, **`vocab-edits-<slug>.json`**, downloads only when promotions are pending:
  ```json
  { "outcomes": {
      "cd8-tcell-enrichment-cibersort": { "promote": true, "label": "CD8+ T cell enrichment", "merge_into": null } },
    "interventions": {
      "<provisional-code>": { "promote": false, "label": null, "merge_into": "glp1-ra" } } }
  ```
  Per dimension, per **provisional** code: optional `promote` (→validated), `label` (rename display), `merge_into` (an existing code in the same dimension). The UI never lets a validated/grounded code into this file.

### Applier — `tools/normalize/promote.py`
`apply_vocab_edits(edits: dict, vocab_root: Path | None = None, *, apply: bool = False) -> dict` returning `{promoted, relabeled, merged, skipped, impacted_claims, diff}`.
- **promote** → `entry.status = "validated"`.
- **relabel** → `entry.label = <new>` (code unchanged).
- **merge_into target** → fold the provisional entry's `label` + `synonyms` into `target.synonyms`, then **delete** the provisional entry. Because `normalize` re-codes from the **label** (`normalize_run.py:82`), the next normalize maps the folded label → the target code. No per-claim rewrite is performed by the applier.
- **Guards:**
  - Only `provisional` entries are mutable. A `validated` target of an edit is refused and counted in `skipped` (matches the UI lock).
  - `merge_into` target must exist and be the same dimension, else skip + flag.
  - **No crosswalk field is writable** (verified-or-None).
  - **Collision preflight** (Codex Important 1): a relabel/merge whose resulting `label` or any folded synonym (normalized via the same casefold `Vocab.match` uses) already appears as a label/synonym on a *different* entry in the dimension is **rejected** (counted in `skipped` with a reason) — never silently folded, since `Vocab.match` resolves first-in-insertion-order and a collision would recode nondeterministically.
  - Idempotent: promoting an already-validated entry, or a no-op edit, is a counted no-op.
- **Dry-run vs apply** (Codex Critical 1): with `apply=False`, the applier computes and returns the `diff` (per dimension: entries promoted/relabeled/merged/deleted) and `impacted_claims` (scan **all** `stores/*/claims/c_*.json`: every claim whose facet `code` equals a code being merged-away/relabeled, or whose facet `label` would newly resolve differently) **without writing**. With `apply=True`, it first snapshots each touched `./vocab/<dim>.json` to `./vocab/.backups/<dim>-<provided_timestamp>.json`, then writes. Timestamp is injected by the caller (no `Date.now()` in `tools/`).

### CLI — `tools/schema/cli.py`
- `LE vocab promote <vocab-edits-file> [--apply] [--config]`: dry-run by default — prints the diff + impacted-claim/store summary as one JSON object and exits without writing. With `--apply`, writes (after backup) and records a `vocab_promote` ledger phase (add `"vocab_promote"` to `ledger.PHASES`). The ledger detail carries the counts + impacted-claim count.
- `reviews import` is untouched (claim-only).

### Propagation
After `--apply`, the operator re-runs synthesis: `normalize → canonicalize → mismatch → dashboard`. Two correctness fixes this feature requires:
- **Canonical clean-rebuild** (Codex Critical 2): `canonicalize` (`tools/canonical/rollup.py`) must delete orphaned `q_*.json` whose code tuple no longer matches any current claim before/while writing the fresh set, so a merge that removes a code cannot leave a dangling `CanonicalQuestion` that `mismatch` (`compute.py:100`) would still read. (Today `rollup.py:28-30` never clears old files.)
- **Fail-open code validation** (Codex Important 4): in `normalize_run.py` the normalizer-unreachable branch (`:85-91`) keeps a prior `facet.code` even when it is no longer in vocab. Harden it: keep the prior code only if it still resolves in the dimension vocab; otherwise drop it and flag the facet uncoded. Closes the dangling deleted-code hole on an unreachable-normalizer run.

### Back-compat (retained, not removed)
`reviews_io` import and `overlay.apply_to_claim` keep accepting a `field_corrections[*.code]` entry with a `value` key from previously-exported review files (and `tests/test_overlay_code_confirmation.py` stays green). The UI simply stops *producing* new ones. Removing only the UI affordance is additive-safe; removing downstream support would be breaking.

## Section 4 — Error handling + testing

### Error handling (all fail-safe; no network, no LLM)
- `generate.py`: facet code absent from vocab → `code_meta = null` (renders as plain code, no badge/link). Unreadable vocab file → that dimension's lookup is empty; the panel omits it.
- Resolver: crosswalk system with no resolver entry → plain `system:id` text (never a fabricated URL).
- Template: all interpolated text — labels, codes, ontology ids, quotes, full text, locator results — routes through a single `esc()` helper (Codex Minor 1; same stored-XSS/markup-break class opus caught in the dashboard's `</script>` issue).
- `apply_vocab_edits`: unknown dimension/code → skip + count; validated-entry edit → refuse + count; missing/cross-dimension `merge_into` → skip + flag; collision → reject + reason; malformed edits file → error verbatim, **no partial write**; idempotent.
- CLI: missing file → error; empty edits → all-zero counts, no-op; dry-run never writes.

### Testing (TDD, offline fixtures)
1. `generate.py`: `_facet` carries `code_meta {status, crosswalk}` for a grounded code, `null` for an uncoded facet and for a code absent from vocab; payload `vocab` block present per dimension with only the four lean fields.
2. `apply_vocab_edits` (dry-run): returns `diff` + `impacted_claims`, writes nothing; the on-disk vocab is byte-identical after a dry-run.
3. `apply_vocab_edits` (apply): promote → `status=validated`; relabel → `label` changed, code intact; merge → target gains the provisional's label+synonyms and the provisional entry is deleted; a backup file is written before mutation.
4. `apply_vocab_edits` guards: refuse to edit a `validated` entry; missing `merge_into` target skipped+flagged; **collision** (folded label already a synonym on another entry) rejected; unknown dim/code skipped; second apply idempotent (all-zero).
5. `vocab promote` CLI: dry-run prints diff + impacted summary and leaves vocab unchanged; `--apply` writes + records a `vocab_promote` ledger phase.
6. `canonicalize` clean-rebuild: a `q_*.json` keyed on a code no longer present in any claim is removed on the next `canonicalize`.
7. `normalize_run` fail-open hardening: with the normalizer unreachable, a facet carrying a code that is no longer in vocab is dropped + flagged uncoded (not kept).
8. Integration: a provisional outcome code, `apply_vocab_edits(promote)` → re-`normalize` → the claim's `outcome.code` is the same code now `validated` (`code_status` validated); a `merge_into` case → re-`normalize` re-codes the claim to the target code, and `canonicalize` produces no orphaned question for the deleted code.
9. Template resolver/locator/panel are JS (presentation) — verified by manual Chrome render (chips, per-system links, locator jump by `claim_id`, panel filter, promote affordance), not python-unit-tested.

## File structure

| File | Change |
|---|---|
| `tools/review/generate.py` | load central vocab; `_facet(f, dim)` adds `code_meta`; embed lean `vocab` block |
| `tools/review/template.html` | code chips + resolver map; global locator (anchor on `claim_id`); `study_id` display; vocab panel; promote affordance; `vocab-edits` export; drop `.code` emission; `esc()` helper |
| `tools/normalize/promote.py` | **new** — `apply_vocab_edits` (promote/relabel/merge, guards, collision preflight, dry-run/apply, backup, impacted scan) |
| `tools/schema/cli.py` | **new** `vocab promote` subcommand (dry-run default, `--apply`); wire into dispatch |
| `tools/state/ledger.py` | add `"vocab_promote"` to `PHASES` |
| `tools/canonical/rollup.py` | clean-rebuild: remove orphaned `q_*.json` |
| `tools/pipeline/normalize_run.py` | fail-open branch keeps a prior code only if it still resolves in vocab |

No schema change, no new dependency.

## Out of scope (YAGNI / deferred)

- Hand-typed ontology crosswalk IDs in the UI — grounding stays with the BioPortal crosswalk tool (verified-or-None).
- Store-local vocab overlay (Approach C) — promotion mutates the shared central vocab deliberately, gated by dry-run + `--apply` + backup.
- Editing/curating `validated` or grounded entries from the UI — locked.
- A standalone vocab-browser outside the review UI — the panel rides inside the review HTML.
- Auto-running synthesis after `--apply` — the operator re-runs `normalize → canonicalize → mismatch → dashboard` (or `refresh`) explicitly.

## Reused interfaces

`Vocab.load`/`Vocab.match`/`VocabEntry`/`VOCAB_ROOT` (`tools/normalize/vocab.py`); `generate_review_html`/`_facet`/`_claim_payload` (`tools/review/generate.py`); the `__DATA__` splice + localStorage marks + export flow (`template.html`); `reviews_io` import + `overlay.apply_to_claim` (`*.code` back-compat only); `run_normalize`'s unconditional `_resolve_code` loop + fail-open branch (`normalize_run.py:82,85-91`); `build_canonical_questions` (`tools/canonical/rollup.py`); `mismatch` readers (`tools/mismatch/compute.py`, `cluster.py`); the ledger `PHASES` + phase-recording (`tools/state/ledger.py`). No new dependency, no schema change.
