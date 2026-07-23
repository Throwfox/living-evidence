# Web UI — Per-Field PICO Narrow + Auto-Scroll — Design

> **Status (2026-07-23):** Design approved. NOT yet implemented. Revises `docs/specs/2026-07-23-pico-narrow-multi-option.md` decision 4 ("one unified panel, three entry points" — the whole-page "Narrow with AI" button) by splitting the mid-wizard narrow action into 5 per-field buttons, and adds anchor-based auto-scroll after applying an option. The automatic first-arrival whole-PICOS call and the confirm-page "Refine PICO with AI" entry point are both unchanged.

**Goal:** Let the user narrow one PICO component at a time instead of only ever narrowing all five at once, and have the page automatically scroll to the next section after picking an option, so working through all five fields reads as a natural top-to-bottom flow.

**Why now:** Direct feedback after the multi-option redesign shipped: a single whole-page "Narrow with AI" button forces the user to scroll back up to see which field(s) got new options, and after applying one there's no cue to move to the next field.

## Decisions (locked in brainstorming 2026-07-23)

1. **The whole-page "Narrow with AI" button (inside `pico.html`'s own actions row) is removed**, replaced by a "Narrow this with AI" button inside each of the 5 field sections. Narrowing is always scoped to the field the button lives in.
2. **The LLM call itself is scoped to one field**, not just the display. `refine_picos`/`IntelligenceAgent.refine_picos`/`OpenRouterIntentRefiner.refine_picos` gain an optional `field: str | None = None` parameter. When set, the user message tells the model to propose options for that component alone; the tools-layer result is additionally filtered defensively to that field (drops anything else the model returns for other fields, in case it doesn't fully comply).
3. **Two things are explicitly unchanged:**
   - The automatic whole-PICOS call on first arrival at the `pico` step (`protocol_step`'s auto-refine branch) — still calls `_refine` with no `field`, exactly as today.
   - The confirm-page "Refine PICO with AI" button (`confirm.html`, `return_to=confirm`) — still posts to `/protocol/narrow` with no field, still a whole-PICOS call.
4. **Narrowing one field merges into, rather than replacing, the pending panel state.** Today, `/protocol/narrow` always builds a fresh `narrow_result` from scratch, discarding whatever was previously pending. That's fine for a whole-PICOS call (nothing to preserve — it's asking about everything again), but wrong for a per-field call: narrowing Intervention must not make Population's already-shown pending options vanish. When `field` is set, the route first reconstructs the existing pending state via `_narrow_from_form` (the same helper `pico/apply` already uses), then merges the fresh single-field result into it — replacing only that field's `options` entry (or removing it if the model now returns nothing for that field), appending any new `clarifying_questions` not already present, and keeping the latest `note`.
5. **Auto-scroll via URL fragments, no JavaScript.** Every field's container gets `id="section-<field>"`; the actions row gets `id="pico-actions"`. A per-field narrow button's `formaction` anchors back to its own section (`#section-<field>` — so the reloaded page lands where the new options just appeared, not back at the top). An apply ("Use this wording") button's `formaction` anchors to the *next* field in P-I-C-O-S order, or to `#pico-actions` when applying the last field's (Study design's) option. A normal full-page form submission to a URL with a `#fragment` makes the browser scroll to that element on its own — this needs no script.

## Components touched

### `src/living_evidence/agent/interfaces.py`

`IntelligenceAgent.refine_picos` Protocol signature gains `field: str | None = None`; docstring updated to describe the scoped-call contract ("when `field` is given, propose options for that component only").

### `src/living_evidence/agent/prompts/picos.py`

No change to `REFINE_SYSTEM` itself (the system prompt already describes the general options-with-reasoning contract for however many components are asked about). The per-call scoping instruction is a **user-message** addition, not a system-prompt change (see below) — keeps one shared system prompt for both modes.

### `src/living_evidence/agent/openrouter_intent.py`

`OpenRouterIntentRefiner.refine_picos(self, picos, research_question, field=None)`: when `field` is given, the user message adds an explicit instruction: focus only on that component, omit every other component from `options`, and only include a clarifying question if it is specifically about that component. When `field` is `None`, the user message is unchanged from today.

### `src/living_evidence/tools/intent/refine.py`

`refine_picos(picos, research_question, agent=None, field=None)`: forwards `field` to `agent.refine_picos(picos, research_question, field=field)`. After `_sanitize_options` runs (unchanged), when `field` is not `None`, defensively drop every key in the sanitized `options` dict except `field` itself (the model is asked to scope itself, but the tools layer doesn't trust that alone). `vague_fields` (the deterministic pre-check) stays whole-PICOS regardless — it's cheap, offline, and not user-facing on its own.

### `src/living_evidence/webapp/routes/protocol.py`

- `_refine(request, picos, research_question, field=None)`: gains the `field` passthrough parameter.
- `protocol_narrow` rewritten: reads an optional `narrow_field` form value (present only when a per-field button was clicked — the confirm-page button and any legacy whole-PICOS caller never send it). When `narrow_field` is absent: behaves exactly as today (fresh whole-PICOS `_refine` call, full replace). When present: reconstructs the existing pending state via `_narrow_from_form(form)`, runs `_refine(..., field=narrow_field)`, and merges per decision 4 above.
- `protocol_step`'s auto-refine branch and `protocol_pico_refine_done`: **unchanged** (both already call `_refine` with no `field`).
- `protocol_pico_apply`: **unchanged** — the anchor-fragment addition lives entirely in the template's `formaction` URLs, not in how the route parses the request.

### `src/living_evidence/webapp/templates/protocol/pico.html`

- Each field's `<div class="row" ...>` gets `id="section-{{ f }}"`.
- The `<div class="actions">` row gets `id="pico-actions"`.
- Inside each field's block, capture the field's own index into a plain variable before entering the per-option inner loop (Jinja's `loop` shadows to the innermost `for`, so the outer index must be captured explicitly): `{% set field_idx = loop.index0 %}`. Compute the next-field anchor once per field: `{% set next_anchor = 'section-' + pico_fields[field_idx + 1] if field_idx + 1 < pico_fields|length else 'pico-actions' %}`.
- Each field gets its own "Narrow this with AI" button: `name="narrow_field" value="{{ f }}"`, `formaction="/store/{{ slug }}/protocol/narrow#section-{{ f }}"`.
- Every "Use this wording" button's `formaction` gains the fragment: `formaction="/store/{{ slug }}/protocol/pico/apply#{{ next_anchor }}"`.
- The bottom `<div class="actions">` block's whole-page "Narrow with AI" button is removed. The primary advance button ("Next: Search query" / "Save & update query/criteria") is unchanged — no fragment needed, it navigates to a different step entirely.

### `src/living_evidence/webapp/templates/protocol/confirm.html`

No change — its "Refine PICO with AI" button already posts to `/protocol/narrow` without a `narrow_field`, which continues to mean "whole-PICOS, full replace," matching decision 3.

## Data flow

Per-field narrow: user clicks Population's "Narrow this with AI" → `POST /protocol/narrow` with `narrow_field=population` + every other current field value/pending-option hidden input → route reconstructs existing pending options (all fields) → calls `_refine(..., field="population")` → merges the fresh Population-only result into the reconstructed state, leaving every other field's pending options untouched → re-renders `pico.html`, browser lands on `#section-population` where the new options now show.

Apply: user clicks "Use this wording" under Population's option 1 → `POST /protocol/pico/apply` with `apply=population:1` → (unchanged mechanism) sets `population`, reconstructs the rest of the panel → browser lands on `#section-intervention` (the next field) because that button's `formaction` carried that fragment.

## Error handling

Unchanged fail-open contract: a field-scoped call with no `openrouter_api_key` or on `RefineUnreachable` returns the same shape (`options: {}`, `note` set) as today — `refine_picos`'s existing fail-open branches don't call the agent at all in that case, so `field` scoping never affects them.

## Testing (TDD, offline)

`tests/test_intent_refine.py`:
1. `refine_picos(picos, rq, agent=fake, field="population")` calls `agent.refine_picos` with `field="population"` and returns only `population` in `options` even if the fake agent (simulating a non-compliant model) also returns entries for other fields.
2. `refine_picos(..., field=None)` (the default) behaves exactly as before — no regression.
3. `OpenRouterIntentRefiner.refine_picos(picos, rq, field="outcome")` builds a user message containing the field-scoping instruction; `field=None` builds today's unscoped message (assert on the fake `post`'s captured payload).

`tests/webapp/test_protocol_wizard.py`:
4. `POST /protocol/narrow` with `narrow_field=population` and a fake refiner that asserts it received `field="population"` returns options for `population` only, rendered inside `#section-population`.
5. Narrowing `intervention` after `population` already has pending options (carried as hidden fields in the POST body, as a real browser would) leaves `population`'s options present in the response — the merge-not-replace behavior from decision 4.
6. `POST /protocol/narrow` with no `narrow_field` (simulating the confirm-page button) still replaces the whole panel as before — existing test coverage from the prior feature already covers this; confirm it still passes unchanged.
7. The rendered `pico.html` contains `id="section-population"` ... `id="section-study_design"` and `id="pico-actions"`.
8. A "Narrow this with AI" button's `formaction` ends in `#section-<its own field>`; a "Use this wording" button's `formaction` ends in `#section-<next field>`, and the last field's (`study_design`'s) option buttons end in `#pico-actions`.
9. The whole-page "Narrow with AI" button no longer appears anywhere in `pico.html`'s rendered output.

## Out of scope (YAGNI)

- Any JavaScript-based smooth scrolling — plain anchor-fragment navigation only, consistent with the rest of this app.
- Scoping the deterministic `vague_fields` pre-check per field — it stays whole-PICOS (cheap, offline, not directly rendered as a per-field UI element).
- Changing the confirm-page "Refine PICO with AI" entry point to also be per-field — it remains whole-PICOS, unchanged.
- Any change to the apply mechanism's `field:index` encoding, `_narrow_from_form`'s option-reconstruction, or the option-count cap (still ≤3) — all unchanged from the prior feature.

## Reused interfaces

`refine_picos`/`OpenRouterIntentRefiner`/`_sanitize_options` (extended, not replaced) from `docs/specs/2026-07-23-pico-narrow-multi-option.md`; `_narrow_from_form`, the `apply=field:index` button convention, and the field/option hidden-field naming scheme (unchanged) from the same spec.
