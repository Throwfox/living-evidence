# Web UI — Multi-Option PICO Narrowing — Design

> **Status (2026-07-23):** Design approved. NOT yet implemented. Revises the LLM-assisted PICO narrowing shipped in `docs/specs/2026-07-22-webui-ai-pico-assist.md` — that spec's decisions 2/3/4 are superseded by this one; decisions 1/5/6 (single combined page, numbered layout, end-of-protocol refine entry point) are unchanged.

**Goal:** After using the shipped PICO-assist feature, the single suggestion-per-field UX was hard to read (a suggested wording and the LLM's general clarifying questions rendered with no visual distinction) and offered no choice — one wording, take it or leave it. This revises `refine_picos` to propose **several candidate wordings per field, each with its own short "why"**, and unifies every entry point (first arrival, explicit "Narrow with AI", end-of-protocol refine) around one choice-driven panel instead of silently pre-filling anything.

**Why now:** Direct hands-on feedback after the first version shipped: (1) the suggested definition and the LLM's reasoning read as one undifferentiated blob, (2) a single field-level suggestion doesn't let the user compare alternatives, and (3) the confirm page's search-query/criteria table overflowed the page width instead of wrapping (a separate, already-fixed CSS bug, noted here for completeness — see "Out of scope").

## Decisions (locked in brainstorming 2026-07-23)

1. **Reasoning is per-option, not per-field.** Each candidate wording carries its own short rationale (why this phrasing is broader/narrower/different), not one shared blurb for the whole field. Denser, but lets the user compare options on their actual merits.
2. **Up to 3 options per field, LLM's call on how many.** The prompt asks for "up to 3 distinct options"; a field that's already fairly specific may come back with 1-2 (or none, meaning it doesn't need narrowing) rather than padding to a fixed count.
3. **No more silent auto-apply, anywhere.** The original design's "automatic pre-fill on arrival" (decision 2 of the prior spec) is retired. First arrival at the `pico` step now behaves exactly like clicking "Narrow with AI": the LLM runs, fields stay as the user left them (empty on first arrival), and options render below each field for the user to pick from explicitly.
4. **One unified panel, three entry points.** First arrival (auto-triggered), the explicit "Narrow with AI" button, and the end-of-protocol "Refine PICO with AI" entry (`return_to=confirm`) all render the same options panel via the same `_refine` call and the same template blocks — no separate "pre-fill" code path anymore.
5. **General clarifying questions stay, clearly separated.** Non-wording questions (e.g. "should preclinical studies be included?") remain a distinct "Open questions" list at the top of the panel, visually separate from the per-field option cards.

## `refine_picos` output shape (breaking change to this function's contract)

```jsonc
{
  "vague_fields": {"population": "empty", ...},        // unchanged, deterministic pre-check
  "clarifying_questions": ["Should preclinical studies count?", ...],  // unchanged key/shape; general, non-wording questions
  "options": {                                          // REPLACES "suggestions": {field: str}
    "population": [
      {"wording": "adults with type 2 diabetes or obesity, hypertensive or normotensive at baseline",
       "reasoning": "Broadens to both hypertensive and normotensive so the union boundary is explicit."},
      {"wording": "adults with type 2 diabetes and pre-existing hypertension",
       "reasoning": "Narrows to only the hypertensive subgroup, if that's the actual scope."}
    ],
    "intervention": [ ... up to 3 ... ],
    "comparator": [...], "outcome": [...], "study_design": [...]
    // a field may be entirely absent from "options" if the LLM judges it already specific enough
  },
  "llm": true,
  "note": "..."   // present only when llm=false (no agent) or the agent raised RefineUnreachable
}
```

- `PICOS_FIELDS` (population/intervention/comparator/outcome/study_design) unchanged.
- Sanitization in `tools/intent/refine.py` must be defensive about untrusted agent JSON: any field's option list that isn't a list of `{wording, reasoning}`-shaped dicts is dropped for that field (fail-open — a malformed field's options are just omitted, not a hard error); `wording`/`reasoning` coerced to `str`; caps each field's list at 3 entries even if the agent returns more.

## Components touched

### `agent/prompts/picos.py` (`REFINE_SYSTEM`)

Rewritten to ask for: (a) up to 3 candidate wordings per still-vague field, each an object with `wording` + a one-sentence `reasoning`, grounded in the research question (same "never invent scope the analyst didn't imply" constraint as today); (b) a separate `clarifying_questions` list only for things that are genuinely open decisions, not phrasing choices. `PICOS_CRITERIA` (the shared rubric, also used by the skill's Phase-0 interview) is unchanged — only the output-contract instructions change.

### `agent/openrouter_intent.py` (`OpenRouterIntentRefiner.refine_picos`)

Forwards `out.get("options", {})` instead of `out.get("suggestions", {})`; `clarifying_questions` forwarding unchanged. No other change — same endpoint, same error handling (`RefineUnreachable` on network/parse failure).

### `agent/interfaces.py` (`IntelligenceAgent.refine_picos` docstring)

Update the return-shape docstring to `{clarifying_questions: [...], options: {facet: [{wording, reasoning}, ...]}}`.

### `tools/intent/refine.py` (`refine_picos`)

- `result["options"] = {}` replaces `result["suggestions"] = {}` in the initial/fail-open dict.
- On a successful agent call, validate `out.get("options")`: for each `PICOS_FIELDS` key present and a list, keep at most 3 entries that are dicts with non-empty `wording`; each kept entry becomes `{"wording": str(...), "reasoning": str(entry.get("reasoning") or "")}`. Fields absent or malformed are simply omitted from `result["options"]` (not an error).
- `clarifying_questions` handling unchanged.

### `webapp/routes/protocol.py`

- **`protocol_step`'s auto-refine branch simplifies**: still triggers when arriving at `pico` with an empty PICOS and a research question set, still calls `_refine(request, picos, research_question)` — but no longer writes anything into `answers`/`orig_*`. It just renders `pico` with `narrow_result=narrow_result`, exactly like `protocol_narrow` does. (This removes the per-field auto-apply loop entirely — one of the simplifications from retiring silent auto-apply.)
- **`_narrow_from_form` rewritten** for the new shape: reconstructs `options` from hidden inputs named `option_<field>_<idx>_wording` / `option_<field>_<idx>_reasoning` (indices `0..2`), and `clarifying_questions` from repeated `open_question` hidden inputs (via `form.getlist`). A field with no `option_<field>_0_wording` present contributes no entry to `options`.
- **`protocol_pico_apply` rewritten** to parse the clicked option identity from a single submitted value instead of a bare field name: the button is `name="apply" value="<field>:<index>"`. Handler splits on the first `:`, validates `field in PICO_FIELDS` and `index` is `0`, `1`, or `2` (400 otherwise), reads `option_<field>_<index>_wording` from the form (400 if missing/empty — mirrors the existing "no suggestion submitted" guard from the shipped version), sets `answers[field]` and `answers[f"orig_{field}"]` to that wording, reconstructs the rest of the panel via `_narrow_from_form`, re-renders `pico`.
- `protocol_narrow`, `protocol_pico_refine_done`, `_drop_pico_scratch`'s scratch-key set (extended to also strip `option_*`-prefixed and `open_question` keys, replacing `suggestion_*`/`narrow_question`/`narrow_note`), `_refiner`/`_refine` helpers: unchanged in spirit, adjusted only for the renamed hidden-field families.

### `webapp/templates/protocol/pico.html`

- Top-of-panel "Open questions" list renders `narrow.clarifying_questions` (unchanged rendering, just re-labeled from "Clarifying questions:" to "Open questions:" for clarity against the new per-option reasoning below).
- The AI-drafted banner condition (any field's live value equals its `orig_<field>`) is unchanged.
- Per field, instead of one suggestion box: loop `narrow.options.get(f, [])` (0-3 entries), each rendering wording + reasoning + a "Use this wording" button (`name="apply" value="{{ f }}:{{ loop.index0 }}"`, `formaction=".../pico/apply"`), preceded by that option's own hidden `option_<f>_<idx>_wording` / `option_<f>_<idx>_reasoning` pair so the panel survives an apply click for a *different* field/option.
- No field is ever pre-filled by rendering alone — textareas always reflect `answers.get(f, "")` exactly as typed/applied, never auto-seeded.

### `skills/living-evidence/SKILL.md`

Its `intent-refine` mention ("get concrete suggestions + clarifying questions") is updated to describe multiple options per field, since the CLI prints the raw `refine_picos` JSON verbatim and the skill's own reasoning about that JSON should match the real shape.

## Data flow (unchanged shape, richer payload)

Research question / current PICOS → `_refine` → `{vague_fields, clarifying_questions, options, llm, note}` → rendered as one panel (open questions + per-field option cards) → user clicks "Use this wording" for any option on any field (repeatable, any order) → field updated + tagged → user either narrows again, advances, or (from confirm) saves & regenerates query/criteria exactly as today.

## Error handling

Unchanged fail-open contract: no `openrouter_api_key` or `RefineUnreachable` → `options: {}`, `clarifying_questions: []`, `note` explains why — panel renders with no cards and the note text, never a 500. Malformed/oversized agent JSON is sanitized (capped at 3 options/field, non-dict entries dropped) rather than raising.

## Testing (TDD, offline)

`tests/test_intent_refine.py` (framework-agnostic, already exists — extend/rewrite):
1. `refine_picos` with an agent returning `{"options": {"population": [{"wording": "...", "reasoning": "..."}, ...]}}` passes the field through capped at 3, coercing to `str`.
2. An `options` entry that isn't a list, or whose items aren't dicts with a non-empty `wording`, is dropped for that field (fail-open, not an error).
3. `options` capped at 3 even if the agent returns more than 3 for a field.
4. Fields absent from the agent's `options` are simply absent from the result (not backfilled with anything).
5. Fail-open paths (no agent / `RefineUnreachable`) still return `options: {}` and the existing `note` text.

`tests/webapp/test_protocol_wizard.py` (rewrite the narrow/apply/auto-prefill tests from the shipped version):
6. Arriving at `pico` with an empty PICOS and a research question renders the options panel (multiple option cards per field) but does **not** pre-fill any textarea.
7. `POST /protocol/narrow` with current field values returns fresh options + reasoning text visibly rendered per option.
8. `POST /protocol/pico/apply` with `apply=population:1` sets `population` to option index 1's wording specifically (not index 0), leaving other fields/pending options intact.
9. `POST /protocol/pico/apply` with an out-of-range index (e.g. `population:5`) or malformed value (missing `:`) → 400.
10. `POST /protocol/pico/apply` when the targeted `option_<field>_<idx>_wording` is missing/empty → 400 (mirrors the existing missing-suggestion guard).
11. End-of-protocol refine (`return_to=confirm`) still force-regenerates query/criteria after an option is applied (unchanged from the shipped version — only the apply mechanism changed).
12. Fail-open: no api key / `RefineUnreachable` still renders 200 with the existing note text, no option cards.

## Out of scope (YAGNI)

- The `base.html` table/`<pre>` line-wrapping CSS fix (`table-layout:fixed`, `word-wrap` on cells, `white-space:pre-wrap` on `<pre>`) — already implemented directly as a pure bug fix, not a design decision; not part of this plan's tasks.
- Per-option "why" for the general `clarifying_questions` list — those remain plain questions, no reasoning attached (reasoning is specifically an options-vs-alternatives concept).
- Ranking/sorting options by confidence, or letting the user request "more options" beyond the LLM's initial up-to-3 — the LLM's own judgment on count is trusted as-is.
- Any change to `webapp/drafting.py`, the query/criteria drafting prompts, or the `Protocol`/`Picos` schema.

## Reused interfaces

`tools/intent/refine.py: refine_picos` (contract revised, function/signature unchanged); `agent/openrouter_intent.py: OpenRouterIntentRefiner`; `agent/prompts/picos.py: PICOS_CRITERIA` (unchanged); the existing `formaction`-based multi-button single-form pattern and `_drop_pico_scratch`/`_narrow_from_form` helpers from `docs/specs/2026-07-22-webui-ai-pico-assist.md` (extended, not replaced).
