# Web UI — LLM-Assisted PICO Definition — Design

> **Status (2026-07-22):** Design approved. NOT yet implemented. Adds OpenRouter-backed PICO/study-design pre-fill and refinement to the protocol wizard in `webapp/`. Query and inclusion/exclusion drafting already exist and are unchanged.

**Goal:** When a user sets up a new protocol in the web UI, the PICO (Population/Intervention/Comparator/Outcome) + Study design fields should arrive pre-filled by an LLM from the research question, be editable, and be refinable on demand — both while defining them and again at the end of the wizard, after the search query and inclusion/exclusion criteria have also been drafted.

**Why now:** The wizard today (`webapp/routes/protocol.py`) walks five separate PICO steps, one bare textarea per step, with no LLM assistance — the analyst free-types every field, mirroring the old skill's manual Phase-0 interview instead of the assisted `LE intent-refine` path that already exists for the CLI. This closes that gap and reuses `tools/intent/refine.py` (`refine_picos`) end to end rather than inventing a new prompt.

## Decisions (locked in brainstorming 2026-07-22)

1. **Layout = single combined PICO page.** The wizard's five per-field steps collapse into one `pico` step. `STEPS` becomes `["research_question", "pico", "query", "criteria", "confirm"]` (5 steps, was 8).
2. **Initial pre-fill = automatic on arrival.** The first time the `pico` step renders for a protocol with no PICOS yet and a non-empty research question, the handler calls `refine_picos({}, research_question, agent)` and uses `suggestions` to pre-fill the (empty) fields. No button needed for the first draft.
3. **Narrowing = reuse `refine_picos`, one whole-PICO-block action.** A single "Narrow with AI" button re-runs `refine_picos(current_picos, research_question, agent)` and shows `clarifying_questions` plus a per-field suggestion with a "Use this wording" apply button. No new LLM prompt — same function, same agent, called again with the live field values.
4. **AI-origin visibility.** A banner above the form ("✨ AI-drafted from your research question — review and edit before continuing") appears whenever any field currently holds unedited AI wording. Each such field also gets a small "AI suggested" tag under its label. Tracked with a hidden `orig_<field>` input per field, holding the last-applied suggestion; the tag/banner render only where the live value still equals `orig_<field>` — pure server-side string comparison, no JS.
5. **Field ordering = guided one-by-one, one page.** All five fields render together (per decision 1) but as a numbered vertical sequence in P→I→C→O→S order — each numbered section shows its label, one-line hint, AI suggestion (if any) with "Use this wording", and the editable textarea, before the next section — rather than a flat grid.
6. **End-of-protocol refine.** The `confirm` step (last step, after query + criteria are drafted) gets a "Refine PICO with AI" button. It re-enters the same narrow flow from decision 3. If the user applies a suggested change from this entry point, the search query and inclusion/exclusion/scope are **automatically regenerated** (via the existing `_draft_query`/`_draft_criteria`, forced rather than only-if-empty) before returning to `confirm`, so nothing drifts out of sync with the edited PICO.

## Architecture

```
GET  /store/{slug}/protocol            (research_question step, unchanged)
POST /store/{slug}/protocol            (advance; "pico" is now the 2nd step)
                                             │
                          pico step first render, PICOS empty
                                             │
                          refine_picos({}, rq, agent) ──> suggestions pre-fill answers
                                             │
                     ┌───────────────────────┴────────────────────────┐
                     │                                                 │
        POST /store/{slug}/protocol/narrow             POST /store/{slug}/protocol/pico/apply
        (current fields -> refine_picos again)         (accept one suggested field -> answers[field])
                     │                                                 │
                     └──────────────────> renders protocol/pico.html <─┘
                                             │
                                   "Next" (return_to=forward)
                                             │
                                    query -> criteria -> confirm
                                             │
                          "Refine PICO with AI" (return_to=confirm)
                                             │
                          renders protocol/pico.html (return_to=confirm)
                                             │
                     apply suggestion(s) same as above, then:
                          POST /store/{slug}/protocol/pico/refine-done
                                             │
                     force _draft_query + _draft_criteria ──> renders confirm.html
```

Everything routes through the existing framework-agnostic `refine_picos` (tools layer) and `OpenRouterIntentRefiner` (agent layer) — no new LLM prompt, no schema change. All new code is in `webapp/routes/protocol.py` and `webapp/templates/protocol/`.

## Components

### `webapp/routes/protocol.py` changes

- `PICO_FIELDS`, `FIELD_META` unchanged (already keyed by field name — reused for the numbered sections).
- `STEPS` becomes `["research_question", "pico", "query", "criteria", "confirm"]`.
- `_render_step` drops the `pico_field.html` branch (no more per-field template); always renders `f"protocol/{step}.html"`. Gains an optional `narrow_result: dict | None = None` param, passed to the template context as `narrow` (holds `clarifying_questions`/`suggestions`/`note` from the last `refine_picos` call, or `None`).
- New `_refiner(request) -> tuple[OpenRouterIntentRefiner | None, dict]`, mirroring `_drafter`: resolves `cfg.get("openrouter_api_key")` and `cfg.get("models", {}).get("intent") or cfg.get("models", {}).get("classify") or "anthropic/claude-sonnet-4.6"`, matching the CLI's `intent-refine` handler exactly.
- New `_refine(request, picos, research_question) -> dict`: calls `refine_picos(picos, research_question, agent)` where `agent` comes from `_refiner`; always returns (fail-open is built into `refine_picos` itself — this wrapper just resolves the agent).
- `protocol_step` (existing POST handler): when `next_step == "pico"` and all `PICO_FIELDS` are empty and `research_question` is non-empty, calls `_refine(request, {}, research_question)`; applies `suggestions` into `answers` and records each applied field's value into `answers[f"orig_{field}"]` for the AI-tag comparison. Renders `pico` step with this `narrow_result` so the initial suggestions are visible in the same "AI suggested" styling as an explicit narrow.
- New `POST /store/{slug}/protocol/narrow`: reads current field values + `research_question` + `return_to` from the form, calls `_refine`, re-renders `protocol/pico.html` with the live field values (unchanged) plus the fresh `narrow_result`.
- New `POST /store/{slug}/protocol/pico/apply`: reads current field values, a `field` name and its suggested value (from the "Use this wording" button, via `formaction` + a same-named hidden input carrying the suggestion text), plus `return_to` and the still-live `narrow_result` fields (re-submitted as hidden inputs so the panel doesn't collapse after one apply); sets `answers[field]` and `answers[f"orig_{field}"]` to the suggestion; re-renders `protocol/pico.html`.
- New `POST /store/{slug}/protocol/pico/refine-done`: only reachable when `return_to == "confirm"`. Reads current field values + `research_question` + the already-drafted `query_text`/`inclusion`/`exclusion`/`scope_string` (carried as hidden fields), force-calls `_draft_query`/`_draft_criteria` (bypassing the existing only-if-empty guard — this path always wants regeneration), and renders `protocol/confirm.html` with the refreshed answers.
- `protocol_confirm` (existing): unchanged.

### `webapp/templates/protocol/pico.html` (new, replaces `pico_field.html`)

- One `<form>` per no-JS convention. Numbered sections for each of `PICO_FIELDS`, each rendering: number + `FIELD_META[field].label`, `FIELD_META[field].hint`, an "AI suggested" tag when `answers[field] == answers['orig_' + field]` and non-empty, the suggestion text + "Use this wording" button (`formaction="/store/{slug}/protocol/pico/apply"`) when `narrow.suggestions[field]` is present and differs from the live value, and the editable `<textarea>`.
- Top-of-page banner shown when any field currently carries unedited AI wording (same equality check, `any()` across fields).
- `narrow.clarifying_questions` rendered as a plain list above the fields when present.
- Hidden `return_to` input (default `"forward"`; `"confirm"` when arrived via the end-of-protocol entry point) carried by every button on the page.
- Buttons: "Narrow with AI" (`formaction=".../protocol/narrow"`), and the primary advance button whose label/target depends on `return_to`: `"Next →"` → `formaction="/store/{slug}/protocol"` (existing forward flow, `step=pico`) when `return_to == "forward"`; `"Save & update query/criteria"` → `formaction=".../protocol/pico/refine-done"` when `return_to == "confirm"`.

### `webapp/templates/protocol/confirm.html`

- Add a "Refine PICO with AI" button, `formaction=".../protocol/narrow"`, carrying a hidden `return_to=confirm` plus all current answers (PICO fields, research_question, query_text, inclusion/exclusion/scope_string) so nothing is lost if the user backs out of the panel without applying anything.

## Data flow

Research question (typed) → `refine_picos({}, rq, agent)` (auto, on first arrival) → pre-filled PICO fields, tagged as AI-origin → user edits/accepts inline or via "Narrow with AI" (repeat calls to the same function with live values) → user advances to query/criteria (existing drafters, unchanged) → confirm → optional "Refine PICO with AI" loops back into the same narrow mechanism → applying a change there forces query/criteria regeneration → confirm → `protocol_confirm` persists via `set_protocol`/`save_state` (unchanged).

## Error handling

- `refine_picos` is already fail-open: no `openrouter_api_key` or an unreachable/unparseable LLM call returns `{vague_fields, clarifying_questions: [], suggestions: {}, llm: False, note: "..."}` instead of raising. The pico page always renders; when `llm` is `False`, the AI banner/tags/suggestions simply do not appear, and `narrow.note` is shown as a small inline notice (mirrors the CLI's behavior) instead of a suggestion panel. No new failure mode is introduced by this feature.
- `pico/refine-done` reuses `_draft_query`/`_draft_criteria`, which are themselves already fail-open via `DraftingUnreachable` → `fallback_query`/`fallback_criteria`. Forcing regeneration cannot fail harder than the existing query/criteria steps do today.
- Malformed/missing `field` on `pico/apply` (e.g. a field name outside `PICO_FIELDS`) is a 400 — same defensive posture as the existing `protocol_step`'s reliance on `STEPS.index`.

## Testing (TDD, offline)

Rewritten/added to `tests/webapp/test_protocol_wizard.py`, mocking `OpenRouterIntentRefiner`/`OpenRouterProtocolDrafter` the same way existing tests mock the drafter (`monkeypatch.setattr`, injected fake classes — no network):

1. Wizard walks `research_question -> pico -> query -> criteria -> confirm` (5 steps, updated from the old 8-step `pico_order` loop) and persists the protocol, fallback path (no `openrouter_api_key`).
2. Arriving at `pico` with an empty PICOS and a configured `openrouter_api_key` auto-calls the refiner and pre-fills all empty fields from `suggestions`; fields the refiner didn't touch stay empty.
3. Pre-filled fields render with the AI-origin tag (`orig_<field>` equals the live value); editing a field before re-render (simulated via a subsequent POST with a changed value) drops the tag.
4. `POST .../protocol/narrow` with current field values calls `refine_picos` again and returns `clarifying_questions` + `suggestions` in the rendered context.
5. `POST .../protocol/pico/apply` sets exactly the targeted field (and its `orig_` pair) and leaves other fields/the rest of `narrow_result` untouched.
6. Editing an existing protocol (`test_wizard_prefills_from_existing_protocol_on_edit` equivalent) does **not** trigger auto pre-fill — a non-empty PICOS on arrival skips the automatic `refine_picos` call.
7. `POST .../protocol/pico/refine-done` force-regenerates `query_text` and `inclusion`/`exclusion`/`scope_string` even when they were already non-empty, and renders `confirm.html` with the new values.
8. No `openrouter_api_key` configured → `pico` step renders with no banner/tags/suggestions and no exception; `narrow.note` explains the LLM is off (mirrors `refine_picos`'s fail-open `note`).
9. Refiner raising `RefineUnreachable` (simulated network failure) → `pico`/`narrow`/`refine-done` all still render normally with the deterministic `vague_fields` only, no 500.

## Out of scope (YAGNI)

- A new LLM prompt or agent method — `refine_picos`/`OpenRouterIntentRefiner` are reused unmodified.
- Per-field narrow (narrowing one field at a time) — decision 3 is a single whole-PICO-block action.
- JS-driven progressive disclosure of fields — the numbered layout (decision 5) is a static, one-page render.
- Any change to `webapp/drafting.py`, the query/criteria drafting logic itself, or the underlying `Protocol`/`Picos` schema.
- Persisting `narrow_result` server-side — it is carried as hidden form fields for the lifetime of one page render, same pattern as every other wizard answer.

## Reused interfaces

`tools/intent/refine.py: refine_picos` (framework-agnostic, fail-open); `agent/openrouter_intent.py: OpenRouterIntentRefiner`; `agent/prompts/picos.py: PICOS_CRITERIA`/`REFINE_SYSTEM` (unchanged, not touched); `webapp/drafting.py: OpenRouterProtocolDrafter`/`fallback_query`/`fallback_criteria` (unchanged, now also called from the new `refine-done` route); the config resolution pattern from the CLI's `intent-refine` handler (`cfg.get("models", {}).get("intent") or ... .get("classify") or "anthropic/claude-sonnet-4.6"`); the existing `formaction`-based multi-button single-form pattern from `webapp/templates/stages/find.html`.
