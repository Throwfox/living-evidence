# Multi-Option PICO Narrowing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Revise `refine_picos`'s contract so it proposes up to 3 candidate wordings per PICO field (each with its own one-sentence reasoning) instead of one flat suggestion, retire silent auto-apply everywhere (first arrival now shows the same choice-driven panel as an explicit "Narrow with AI"), and keep "open questions" (non-wording decisions) visually separate from the per-field option cards.

**Architecture:** The output-contract change (`suggestions: {field: str}` → `options: {field: [{wording, reasoning}, ...]}`) starts in the framework-agnostic `tools/intent/refine.py`, flows through the OpenRouter backend (`agent/openrouter_intent.py`) and its prompt (`agent/prompts/picos.py`), and finally reaches the webapp (`webapp/routes/protocol.py` + `webapp/templates/protocol/pico.html`), where every option gets a stable `field:index` identity so its own no-JS `formaction` button can apply it without colliding with other options' hidden fields.

**Tech Stack:** Same as the shipped PICO-assist feature — Python/pytest (offline, injected fakes), FastAPI + Jinja2, no JavaScript.

**Design doc:** `docs/specs/2026-07-23-pico-narrow-multi-option.md` (read this first for full rationale; this plan only shows the mechanics). Supersedes decisions 2/3/4 of `docs/specs/2026-07-22-webui-ai-pico-assist.md`; decisions 1/5/6 of that spec are unchanged.

---

## Task 1: Tools-layer contract — `options` replaces `suggestions`

**Files:**
- Modify: `src/living_evidence/tools/intent/refine.py`
- Modify: `src/living_evidence/agent/interfaces.py`
- Modify: `tests/test_intent_refine.py`

This task changes ONLY the framework-agnostic orchestration layer (`refine_picos`) and the `IntelligenceAgent` Protocol docstring. It does not touch the OpenRouter backend or the webapp — those still call/consume the old shape until Tasks 2-3 land, so this task's own tests are self-contained (they exercise `refine_picos` directly with a fake agent, not the real OpenRouter backend).

- [ ] **Step 1: Rewrite the fail-open/sanitization tests**

Replace `tests/test_intent_refine.py`'s `test_no_agent_returns_deterministic_only` and `test_agent_success_merges_questions_and_suggestions` (delete the latter) with:

```python
def test_no_agent_returns_deterministic_only():
    r = refine_picos({"population": "patients"}, "does GLP-1 cause cancer?")
    assert r["llm"] is False
    assert r["clarifying_questions"] == [] and r["options"] == {}
    assert "population" in r["vague_fields"] and "note" in r


def test_agent_success_keeps_wellshaped_options_capped_at_three():
    agent = _FakeAgent(out={
        "clarifying_questions": ["Which cancer types?"],
        "options": {
            "population": [
                {"wording": "adults with type 2 diabetes or obesity", "reasoning": "broadens to at-risk population"},
                {"wording": "adults with type 2 diabetes and pre-existing hypertension", "reasoning": "narrows to hypertensive subgroup"},
                {"wording": "adults aged 40-70 with type 2 diabetes", "reasoning": "adds an age boundary"},
                {"wording": "a fourth option that should be dropped", "reasoning": "over the cap"},
            ],
            "bogus_key": [{"wording": "ignored", "reasoning": "ignored"}],
        }})
    r = refine_picos({"population": "patients"}, "GLP-1 and cancer", agent=agent)
    assert r["llm"] is True
    assert r["clarifying_questions"] == ["Which cancer types?"]
    assert list(r["options"].keys()) == ["population"]
    assert len(r["options"]["population"]) == 3
    assert r["options"]["population"][0] == {
        "wording": "adults with type 2 diabetes or obesity",
        "reasoning": "broadens to at-risk population"}


def test_agent_options_with_malformed_entries_are_dropped():
    agent = _FakeAgent(out={
        "clarifying_questions": [],
        "options": {
            "population": "not a list",                       # whole field dropped
            "intervention": [{"wording": ""}, "not a dict",     # both entries dropped
                             {"wording": "GLP-1 RA use"}],       # kept, reasoning defaults to ""
            "outcome": [],                                      # empty list -> field absent from result
        }})
    r = refine_picos({}, "rq", agent=agent)
    assert "population" not in r["options"]
    assert "outcome" not in r["options"]
    assert r["options"]["intervention"] == [{"wording": "GLP-1 RA use", "reasoning": ""}]


def test_agent_options_not_a_dict_is_empty():
    agent = _FakeAgent(out={"clarifying_questions": [], "options": ["not", "a", "dict"]})
    r = refine_picos({}, "rq", agent=agent)
    assert r["options"] == {}
```

- [ ] **Step 2: Run to verify failure**

Run: `/c/Users/teddy/miniconda3/python.exe -m pytest tests/test_intent_refine.py -v`
Expected: FAIL — `refine_picos` still produces `"suggestions"`, not `"options"`, and has no capping/sanitization logic for a list-of-objects shape.

- [ ] **Step 3: Rewrite `refine_picos` and add `_sanitize_options`**

In `src/living_evidence/tools/intent/refine.py`, replace the `refine_picos` function:

```python
def refine_picos(picos: dict[str, Any], research_question: str,
                 agent: Any | None = None) -> dict[str, Any]:
    """Advisory refine of a draft PICOS. Never writes; never raises for the caller.

    Returns:
      {
        "vague_fields": {field: reason},         # deterministic pre-check
        "clarifying_questions": [str, ...],      # open (non-wording) questions from the agent (else [])
        "options": {field: [{"wording": str, "reasoning": str}, ...]},  # up to 3/field (else {})
        "llm": bool,                             # whether the LLM call ran
        "note": str,                             # present when the LLM did not run
      }
    """
    result: dict[str, Any] = {
        "vague_fields": detect_vague_fields(picos),
        "clarifying_questions": [],
        "options": {},
        "llm": False,
    }
    if agent is None:
        result["note"] = ("LLM refiner off (no openrouter_api_key); "
                          "showing deterministic vagueness flags only")
        return result
    try:
        out = agent.refine_picos(picos or {}, research_question or "")
    except RefineUnreachable as exc:
        result["note"] = f"LLM refiner unreachable ({exc}); deterministic flags only"
        return result
    cq = out.get("clarifying_questions") if isinstance(out, dict) else None
    opts = out.get("options") if isinstance(out, dict) else None
    result["clarifying_questions"] = [str(q) for q in cq] if isinstance(cq, list) else []
    result["options"] = _sanitize_options(opts)
    result["llm"] = True
    return result


def _sanitize_options(opts: Any) -> dict[str, list[dict[str, str]]]:
    """Keep only well-shaped {field: [{"wording": str, "reasoning": str}, ...]}
    entries from untrusted agent JSON, capped at 3 per field. Malformed items
    (not a dict, or missing/empty `wording`) are dropped rather than raising --
    this function fails open like the rest of refine_picos."""
    if not isinstance(opts, dict):
        return {}
    out: dict[str, list[dict[str, str]]] = {}
    for field, items in opts.items():
        if field not in PICOS_FIELDS or not isinstance(items, list):
            continue
        cleaned: list[dict[str, str]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            wording = item.get("wording")
            if not (isinstance(wording, str) and wording.strip()):
                continue
            cleaned.append({"wording": wording, "reasoning": str(item.get("reasoning") or "")})
            if len(cleaned) == 3:
                break
        if cleaned:
            out[field] = cleaned
    return out
```

- [ ] **Step 4: Update the `IntelligenceAgent.refine_picos` docstring**

In `src/living_evidence/agent/interfaces.py`, replace:

```python
    def refine_picos(self, picos: dict[str, Any],
                     research_question: str) -> dict[str, Any]:
        """Return {clarifying_questions: [...], suggestions: {facet: str}} to
        sharpen a vague PICOS. Raise RefineUnreachable on failure (fail-open)."""
        ...
```

with:

```python
    def refine_picos(self, picos: dict[str, Any],
                     research_question: str) -> dict[str, Any]:
        """Return {clarifying_questions: [...], options: {facet: [{wording, reasoning}, ...]}}
        to sharpen a vague PICOS. Raise RefineUnreachable on failure (fail-open)."""
        ...
```

(This is the `IntelligenceAgent` Protocol's copy near the top of the file — leave the `NotImplementedAgent` class's `refine_picos` below untouched, it has no return-shape docstring to update.)

- [ ] **Step 5: Run to verify these tests pass**

Run: `/c/Users/teddy/miniconda3/python.exe -m pytest tests/test_intent_refine.py -v`
Expected: The 4 tests from Step 1 PASS. Other tests in this file (backend/CLI tests) will still FAIL at this point — that's expected, they're fixed in Task 2. Confirm specifically:

Run: `/c/Users/teddy/miniconda3/python.exe -m pytest tests/test_intent_refine.py -v -k "no_agent_returns or agent_success_keeps or malformed_entries or not_a_dict_is_empty"`
Expected: PASS (4 tests)

- [ ] **Step 6: Commit**

```bash
git add src/living_evidence/tools/intent/refine.py src/living_evidence/agent/interfaces.py tests/test_intent_refine.py
git commit -m "tools/intent: replace flat suggestions with capped per-field options+reasoning"
```

---

## Task 2: Agent layer — OpenRouter backend + prompt rewrite

**Files:**
- Modify: `src/living_evidence/agent/openrouter_intent.py`
- Modify: `src/living_evidence/agent/prompts/picos.py`
- Modify: `tests/test_intent_refine.py`

- [ ] **Step 1: Rewrite the backend + fenced-JSON tests**

In `tests/test_intent_refine.py`, replace `test_backend_parses_json_content` and `test_backend_strips_code_fences`:

```python
def test_backend_parses_json_content():
    from living_evidence.agent.openrouter_intent import OpenRouterIntentRefiner
    body = json.dumps({"clarifying_questions": ["Q1"],
                       "options": {"outcome": [{"wording": "colorectal cancer incidence",
                                                "reasoning": "specific endpoint"}]}})
    r = OpenRouterIntentRefiner("k", "m", post=_fake_post(body))
    out = r.refine_picos({"population": "patients"}, "rq")
    assert out["clarifying_questions"] == ["Q1"]
    assert out["options"]["outcome"] == [{"wording": "colorectal cancer incidence",
                                          "reasoning": "specific endpoint"}]


def test_backend_strips_code_fences():
    from living_evidence.agent.openrouter_intent import OpenRouterIntentRefiner
    fenced = "```json\n" + json.dumps({"clarifying_questions": [], "options": {}}) + "\n```"
    r = OpenRouterIntentRefiner("k", "m", post=_fake_post(fenced))
    out = r.refine_picos({}, "rq")
    assert out == {"clarifying_questions": [], "options": {}}
```

(`test_backend_network_error_raises_unreachable` and `test_backend_unparseable_raises_unreachable` are unchanged — they don't reference `suggestions`/`options` at all, leave them exactly as they are.)

- [ ] **Step 2: Run to verify failure**

Run: `/c/Users/teddy/miniconda3/python.exe -m pytest tests/test_intent_refine.py -v -k backend_parses_json_content or backend_strips_code_fences`
Expected: FAIL — the backend still returns a `"suggestions"` key.

- [ ] **Step 3: Rewrite `OpenRouterIntentRefiner.refine_picos`'s return statement**

In `src/living_evidence/agent/openrouter_intent.py`, replace:

```python
        return {
            "clarifying_questions": out.get("clarifying_questions", []),
            "suggestions": out.get("suggestions", {}),
        }
```

with:

```python
        return {
            "clarifying_questions": out.get("clarifying_questions", []),
            "options": out.get("options", {}),
        }
```

- [ ] **Step 4: Rewrite `REFINE_SYSTEM`**

In `src/living_evidence/agent/prompts/picos.py`, replace the `REFINE_SYSTEM` assignment:

```python
# System prompt for the refine call. Output contract is strict JSON so the
# tools-layer orchestrator can consume it without heuristics.
REFINE_SYSTEM = (
    "You are helping an evidence-synthesis analyst sharpen a vague PICOS into a "
    "screening protocol a relevance judge can apply consistently.\n\n"
    f"{PICOS_CRITERIA}\n\n"
    "Given the research question and the current (possibly vague) PICOS, do two "
    "things: (1) ask targeted clarifying questions ONLY for components that are "
    "genuinely underspecified, and (2) propose a concrete, sharper wording for "
    "each vague component, grounded in the research question — never invent scope "
    "the analyst did not imply. Leave a component out of `suggestions` if it is "
    "already specific enough.\n\n"
    "Respond with ONLY a JSON object:\n"
    '{"clarifying_questions": ["<question>", ...], '
    '"suggestions": {"population": "<sharper wording>", "intervention": "...", '
    '"comparator": "...", "outcome": "...", "study_design": "..."}}. '
    "Include only the suggestion keys you are actually sharpening."
)
```

with:

```python
# System prompt for the refine call. Output contract is strict JSON so the
# tools-layer orchestrator can consume it without heuristics.
REFINE_SYSTEM = (
    "You are helping an evidence-synthesis analyst sharpen a vague PICOS into a "
    "screening protocol a relevance judge can apply consistently.\n\n"
    f"{PICOS_CRITERIA}\n\n"
    "Given the research question and the current (possibly vague) PICOS, do two "
    "things: (1) for each component that is genuinely underspecified, propose up "
    "to 3 distinct, concrete candidate wordings, each grounded in the research "
    "question — never invent scope the analyst did not imply — and each paired "
    "with a one-sentence reasoning explaining what that specific wording does "
    "differently (broader/narrower/different boundary) from the others. Omit a "
    "component entirely from `options` if it is already specific enough; propose "
    "fewer than 3 if you cannot find 3 genuinely distinct wordings. (2) separately, "
    "ask clarifying questions ONLY for things that are a real open decision rather "
    "than a wording choice (e.g. whether to include preclinical studies) — do not "
    "restate a wording choice as a question.\n\n"
    "Respond with ONLY a JSON object:\n"
    '{"clarifying_questions": ["<question>", ...], '
    '"options": {"population": [{"wording": "<candidate wording>", '
    '"reasoning": "<one sentence: what this wording does differently>"}, ...], '
    '"intervention": [...], "comparator": [...], "outcome": [...], '
    '"study_design": [...]}}. '
    "Include only the component keys you are actually proposing options for, and "
    "at most 3 option objects per component."
)
```

- [ ] **Step 5: Run to verify these tests pass, then the full file**

Run: `/c/Users/teddy/miniconda3/python.exe -m pytest tests/test_intent_refine.py -v`
Expected: PASS — all tests in this file now pass (the Task 1 tests, the two rewritten backend tests, and the unaffected network/CLI tests).

- [ ] **Step 6: Commit**

```bash
git add src/living_evidence/agent/openrouter_intent.py src/living_evidence/agent/prompts/picos.py tests/test_intent_refine.py
git commit -m "agent: rewrite REFINE_SYSTEM for multi-option output, rename suggestions->options"
```

---

## Task 3: Webapp — one choice-driven panel, no silent auto-apply, indexed multi-option apply

**Files:**
- Modify: `src/living_evidence/webapp/routes/protocol.py`
- Modify: `src/living_evidence/webapp/templates/protocol/pico.html`
- Modify: `tests/webapp/test_protocol_wizard.py`

**IMPORTANT:** Read the current content of `src/living_evidence/webapp/routes/protocol.py` and `src/living_evidence/webapp/templates/protocol/pico.html` before editing — this task rewrites several existing functions/blocks precisely, and the code below must replace the ACTUAL current text (whitespace may differ slightly from what's quoted here).

- [ ] **Step 1: Rewrite the narrow/apply/auto-arrival tests**

In `tests/webapp/test_protocol_wizard.py`, replace `test_pico_step_auto_prefills_from_llm_when_key_configured` with:

```python
def test_pico_step_shows_options_on_first_arrival_without_prefilling(app_client, monkeypatch):
    """First arrival at pico (empty PICOS + a research question) now behaves
    exactly like an explicit Narrow with AI: the LLM runs and options render,
    but no field is silently pre-filled -- the user must click "Use this
    wording" themselves."""
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    config_path.write_text(json.dumps({"openrouter_api_key": "k"}), encoding="utf-8")

    class FakeRefiner:
        def __init__(self, api_key, model, post=None):
            pass

        def refine_picos(self, picos, research_question):
            return {"clarifying_questions": ["Which agent class?"],
                    "options": {"population": [
                        {"wording": "adults with type 2 diabetes", "reasoning": "adds the core condition"},
                        {"wording": "adults with type 2 diabetes or obesity", "reasoning": "broadens to at-risk population"},
                    ]}}

    import living_evidence.webapp.routes.protocol as protocol_mod
    monkeypatch.setattr(protocol_mod, "OpenRouterIntentRefiner", FakeRefiner)

    r = client.post("/store/demo/protocol",
                    data={"step": "research_question", "research_question": ANSWERS["research_question"]})
    assert r.status_code == 200
    assert "adults with type 2 diabetes" in r.text
    assert "adults with type 2 diabetes or obesity" in r.text
    assert "adds the core condition" in r.text
    assert "broadens to at-risk population" in r.text
    assert "Which agent class?" in r.text
    assert "Open questions:" in r.text
    assert "AI suggested" not in r.text  # nothing was auto-applied
    assert _extract_textarea(r.text, "population") == ""  # field is still empty
```

Replace `test_pico_step_skips_auto_prefill_when_picos_already_set`'s `FakeRefiner.refine_picos` return value (only the return value changes; everything else in that test is unchanged):

```python
        def refine_picos(self, picos, research_question):
            calls.append((picos, research_question))
            return {"clarifying_questions": [], "options": {}}
```

Replace `test_narrow_with_ai_shows_suggestions_and_apply_updates_one_field` entirely with:

```python
def test_narrow_with_ai_shows_multiple_options_and_apply_picks_one(app_client, monkeypatch):
    """Two fields (comparator, outcome) each get 2 candidate options back from
    /narrow. Applying comparator's SECOND option must (a) pull the real
    option_comparator_1_wording hidden input the pico.html response rendered
    -- not a hand-written value -- (b) apply exactly that option, not option 0,
    and (c) leave outcome's options (and comparator's OTHER option) intact,
    proving _narrow_from_form reconstructs the whole panel."""
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    config_path.write_text(json.dumps({"openrouter_api_key": "k"}), encoding="utf-8")

    class FakeRefiner:
        def __init__(self, api_key, model, post=None):
            pass

        def refine_picos(self, picos, research_question):
            return {"clarifying_questions": ["Which comparator and outcome?"],
                    "options": {
                        "comparator": [
                            {"wording": "non-use", "reasoning": "cleanest contrast"},
                            {"wording": "non-use or usual care", "reasoning": "broader, includes standard therapy"},
                        ],
                        "outcome": [
                            {"wording": "incidence of pancreatic cancer", "reasoning": "specific cancer type"},
                        ],
                    }}

    import living_evidence.webapp.routes.protocol as protocol_mod
    monkeypatch.setattr(protocol_mod, "OpenRouterIntentRefiner", FakeRefiner)

    base = {"return_to": "forward", "research_question": ANSWERS["research_question"],
            "population": ANSWERS["population"], "intervention": ANSWERS["intervention"],
            "comparator": "any", "outcome": "any outcome", "study_design": ANSWERS["study_design"]}

    r = client.post("/store/demo/protocol/narrow", data=base)
    assert r.status_code == 200
    assert "Which comparator and outcome?" in r.text
    assert "non-use" in r.text and "non-use or usual care" in r.text
    assert "cleanest contrast" in r.text and "broader, includes standard therapy" in r.text
    assert "incidence of pancreatic cancer" in r.text

    # Pull the real hidden-input values the /narrow response wired up.
    opt_comparator_0 = _extract_hidden(r.text, "option_comparator_0_wording")
    opt_comparator_1 = _extract_hidden(r.text, "option_comparator_1_wording")
    opt_comparator_1_reasoning = _extract_hidden(r.text, "option_comparator_1_reasoning")
    opt_outcome_0 = _extract_hidden(r.text, "option_outcome_0_wording")
    opt_outcome_0_reasoning = _extract_hidden(r.text, "option_outcome_0_reasoning")
    assert opt_comparator_0 == "non-use"
    assert opt_comparator_1 == "non-use or usual care"
    assert opt_outcome_0 == "incidence of pancreatic cancer"

    r2 = client.post("/store/demo/protocol/pico/apply", data={
        **base, "apply": "comparator:1",
        "option_comparator_0_wording": opt_comparator_0,
        "option_comparator_1_wording": opt_comparator_1,
        "option_comparator_1_reasoning": opt_comparator_1_reasoning,
        "option_outcome_0_wording": opt_outcome_0,
        "option_outcome_0_reasoning": opt_outcome_0_reasoning,
        "narrow_question": "Which comparator and outcome?",
        "open_question": "Which comparator and outcome?",
    })
    assert r2.status_code == 200
    assert "AI suggested" in r2.text
    assert _extract_textarea(r2.text, "comparator") == "non-use or usual care"  # option index 1, not 0

    # comparator's option 0 and outcome's option are still pending -- the
    # panel did not collapse after applying comparator's option 1.
    assert _extract_hidden(r2.text, "option_comparator_0_wording") == opt_comparator_0
    assert _extract_hidden(r2.text, "option_outcome_0_wording") == opt_outcome_0
    assert _extract_textarea(r2.text, "outcome") == "any outcome"
```

Replace `test_pico_apply_rejects_unknown_field` and `test_pico_apply_rejects_missing_suggestion` with:

```python
def test_pico_apply_rejects_invalid_apply_target(app_client):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    r = client.post("/store/demo/protocol/pico/apply", data={"apply": "not_a_field:0"})
    assert r.status_code == 400
    r = client.post("/store/demo/protocol/pico/apply", data={"apply": "population:5"})
    assert r.status_code == 400
    r = client.post("/store/demo/protocol/pico/apply", data={"apply": "population-no-colon"})
    assert r.status_code == 400


def test_pico_apply_rejects_missing_option(app_client):
    """A valid apply target with no paired option_<field>_<idx>_wording in the
    POST body must 400, not silently blank that PICO field with a 200."""
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    r = client.post("/store/demo/protocol/pico/apply", data={"apply": "population:0"})
    assert r.status_code == 400
```

- [ ] **Step 2: Run to verify failure**

Run: `/c/Users/teddy/miniconda3/python.exe -m pytest tests/webapp/test_protocol_wizard.py -v`
Expected: Several FAIL — the route/template still use the old `suggestion_<field>`/single-suggestion/`field=` mechanism, and `protocol_step` still auto-applies on arrival.

- [ ] **Step 3: Update the scratch-key constants**

In `src/living_evidence/webapp/routes/protocol.py`, replace:

```python
_PICO_SCRATCH_PREFIXES = ("orig_", "suggestion_")
_PICO_SCRATCH_KEYS = ("narrow_note", "narrow_question", "field", "return_to", "step")
```

with:

```python
_PICO_SCRATCH_PREFIXES = ("orig_", "option_")
_PICO_SCRATCH_KEYS = ("narrow_note", "open_question", "apply", "return_to", "step")
```

- [ ] **Step 4: Rewrite `_narrow_from_form`**

Replace:

```python
def _narrow_from_form(form) -> dict | None:
    """Reconstruct a narrow-result dict from the hidden fields pico.html
    carries between submits, without re-calling the LLM."""
    questions = form.getlist("narrow_question")
    suggestions = {f: form.get(f"suggestion_{f}") for f in PICO_FIELDS if form.get(f"suggestion_{f}")}
    note = form.get("narrow_note") or None
    if not questions and not suggestions and not note:
        return None
    return {"clarifying_questions": list(questions), "suggestions": suggestions, "note": note}
```

with:

```python
def _narrow_from_form(form) -> dict | None:
    """Reconstruct a narrow-result dict from the hidden fields pico.html
    carries between submits, without re-calling the LLM. Options are indexed
    0..2 per field, contiguous from 0 -- pico.html always renders every option
    it was given, so a gap means "no more options for this field", not "an
    option was filtered out"."""
    questions = form.getlist("open_question")
    options: dict[str, list[dict[str, str]]] = {}
    for f in PICO_FIELDS:
        items = []
        for idx in range(3):
            wording = form.get(f"option_{f}_{idx}_wording")
            if not wording:
                break
            items.append({"wording": wording,
                         "reasoning": form.get(f"option_{f}_{idx}_reasoning") or ""})
        if items:
            options[f] = items
    note = form.get("narrow_note") or None
    if not questions and not options and not note:
        return None
    return {"clarifying_questions": list(questions), "options": options, "note": note}
```

- [ ] **Step 5: Simplify `protocol_step`'s auto-refine branch (no more auto-apply)**

Replace:

```python
    if next_step == "pico" and research_question and not any(picos.values()):
        narrow_result = _refine(request, picos, research_question)
        for field, suggestion in narrow_result.get("suggestions", {}).items():
            answers[field] = suggestion
            answers[f"orig_{field}"] = suggestion
        return _render_step(request, slug, next_step, answers, narrow_result=narrow_result)
```

with:

```python
    if next_step == "pico" and research_question and not any(picos.values()):
        # No silent auto-apply -- render the same options panel Narrow with AI
        # uses, and let the user pick, exactly like an explicit narrow would.
        narrow_result = _refine(request, picos, research_question)
        return _render_step(request, slug, next_step, answers, narrow_result=narrow_result)
```

- [ ] **Step 6: Rewrite `protocol_pico_apply`**

Replace:

```python
@router.post("/store/{slug}/protocol/pico/apply")
async def protocol_pico_apply(request: Request, slug: str):
    _store_dir(request, slug)
    form = await request.form()
    field = form.get("field")
    if field not in PICO_FIELDS:
        raise HTTPException(400, f"unknown PICO field {field!r}")
    suggestion = form.get(f"suggestion_{field}", "")
    if not suggestion:
        raise HTTPException(400, f"no suggestion submitted for field {field!r}")
    answers = {k: v for k, v in form.items() if k != "field"}
    answers[field] = suggestion
    answers[f"orig_{field}"] = suggestion
    narrow_result = _narrow_from_form(form)
    return _render_step(request, slug, "pico", answers, narrow_result=narrow_result)
```

with:

```python
@router.post("/store/{slug}/protocol/pico/apply")
async def protocol_pico_apply(request: Request, slug: str):
    _store_dir(request, slug)
    form = await request.form()
    apply_target = form.get("apply", "")
    field, _, idx_str = apply_target.partition(":")
    if field not in PICO_FIELDS or idx_str not in ("0", "1", "2"):
        raise HTTPException(400, f"invalid apply target {apply_target!r}")
    wording = form.get(f"option_{field}_{idx_str}_wording", "")
    if not wording:
        raise HTTPException(400, f"no option submitted for {apply_target!r}")
    answers = {k: v for k, v in form.items() if k != "apply"}
    answers[field] = wording
    answers[f"orig_{field}"] = wording
    narrow_result = _narrow_from_form(form)
    return _render_step(request, slug, "pico", answers, narrow_result=narrow_result)
```

(`protocol_narrow` and `protocol_pico_refine_done` need NO code changes in this task — `protocol_narrow` already just calls `_refine` and renders; `protocol_pico_refine_done` already calls `_drop_pico_scratch`, which picks up the new constants automatically.)

- [ ] **Step 7: Rewrite `pico.html`**

Replace the entire file `src/living_evidence/webapp/templates/protocol/pico.html` with:

```html
{% extends "base.html" %}
{% block content %}
<div class="step">Step {{ step_no }} of {{ total_steps }} &middot; Protocol setup &middot; PICO</div>
<div class="card">
  {% set ns = namespace(any_ai=false) %}
  {% for f in pico_fields %}
    {% if answers.get(f) and answers.get(f) == answers.get('orig_' + f) %}{% set ns.any_ai = true %}{% endif %}
  {% endfor %}
  {% if ns.any_ai %}
  <p class="muted small">&#10024; AI-drafted from your research question &mdash; review and edit before continuing.</p>
  {% endif %}
  {% if narrow and narrow.note %}
  <p class="muted small">{{ narrow.note }}</p>
  {% endif %}
  {% if narrow and narrow.clarifying_questions %}
  <p class="small"><strong>Open questions:</strong></p>
  <ul class="plain small">
    {% for q in narrow.clarifying_questions %}
    <li>&bull; {{ q }}</li>
    {% endfor %}
  </ul>
  {% endif %}
  <form method="post" action="/store/{{ slug }}/protocol">
    <input type="hidden" name="step" value="pico">
    <input type="hidden" name="return_to" value="{{ answers.get('return_to', 'forward') }}">
    {% for k, v in answers.items() if k not in pico_fields
        and not k.startswith('orig_') and not k.startswith('option_')
        and k not in ['return_to', 'narrow_note', 'open_question'] %}
    <input type="hidden" name="{{ k }}" value="{{ v }}">
    {% endfor %}
    {% for f in pico_fields %}
    <input type="hidden" name="orig_{{ f }}" value="{{ answers.get('orig_' + f, '') }}">
    {% endfor %}
    {% if narrow %}
    <input type="hidden" name="narrow_note" value="{{ narrow.note or '' }}">
    {% for q in narrow.clarifying_questions %}
    <input type="hidden" name="open_question" value="{{ q }}">
    {% endfor %}
    {% endif %}
    {% for f in pico_fields %}
    <div class="row" style="flex-direction:column;align-items:stretch;padding:12px 0">
      <h3>{{ loop.index }}. {{ field_meta[f].label }}</h3>
      <p class="muted small">{{ field_meta[f].hint }}</p>
      {% if answers.get(f) and answers.get(f) == answers.get('orig_' + f) %}
      <span class="badge b-done" style="align-self:flex-start">AI suggested</span>
      {% endif %}
      {% if narrow and narrow.options.get(f) %}
      {% for opt in narrow.options[f] %}
      <div class="notice" style="text-align:left;padding:10px">
        <p class="small"><strong>Option:</strong> {{ opt.wording }}</p>
        <p class="muted small">{{ opt.reasoning }}</p>
        <input type="hidden" name="option_{{ f }}_{{ loop.index0 }}_wording" value="{{ opt.wording }}">
        <input type="hidden" name="option_{{ f }}_{{ loop.index0 }}_reasoning" value="{{ opt.reasoning }}">
        <button type="submit" name="apply" value="{{ f }}:{{ loop.index0 }}" class="secondary"
                formaction="/store/{{ slug }}/protocol/pico/apply">Use this wording</button>
      </div>
      {% endfor %}
      {% endif %}
      <textarea name="{{ f }}">{{ answers.get(f, "") }}</textarea>
    </div>
    {% endfor %}
    <div class="actions">
      <button type="submit" class="secondary" formaction="/store/{{ slug }}/protocol/narrow">Narrow with AI</button>
      {% if answers.get('return_to') == 'confirm' %}
      <button type="submit" formaction="/store/{{ slug }}/protocol/pico/refine-done">Save &amp; update query/criteria</button>
      {% else %}
      <button type="submit">Next: Search query</button>
      {% endif %}
    </div>
  </form>
</div>
{% endblock %}
```

- [ ] **Step 8: Run the full test file, then the full suite**

Run: `/c/Users/teddy/miniconda3/python.exe -m pytest tests/webapp/test_protocol_wizard.py -v`
Expected: PASS (all tests — the rewritten ones from Step 1 plus the untouched `test_pico_scratch_fields_do_not_leak_into_query_step`, `test_refine_pico_at_confirm_regenerates_query_and_criteria`, `test_pico_step_renders_without_api_key_configured`, `test_pico_step_fails_open_when_refiner_unreachable`, `test_confirm_page_has_refine_pico_button`, and the 3 base-wizard tests from Task 1 of the original feature).

Run: `/c/Users/teddy/miniconda3/python.exe -m pytest -q`
Expected: PASS, no regressions elsewhere.

- [ ] **Step 9: Commit**

```bash
git add src/living_evidence/webapp/routes/protocol.py \
        src/living_evidence/webapp/templates/protocol/pico.html \
        tests/webapp/test_protocol_wizard.py
git commit -m "webapp: multi-option PICO narrowing with per-option reasoning, no silent auto-apply"
```

---

## Task 4: Doc polish + final regression pass

**Files:**
- Modify: `skills/living-evidence/SKILL.md`

No tests — this is a one-line wording fix so the skill's own description of `intent-refine`'s output matches what it actually returns now, plus a final full-suite sanity check.

- [ ] **Step 1: Update the AI-assist description**

In `skills/living-evidence/SKILL.md`, replace:

```
   **AI-assist (optional, when a PICOS answer stays vague).** If the user's wording is a bare generic ("patients", "any drug", "outcomes"), get concrete suggestions + clarifying questions instead of guessing:
```

with:

```
   **AI-assist (optional, when a PICOS answer stays vague).** If the user's wording is a bare generic ("patients", "any drug", "outcomes"), get up to 3 candidate wordings per component (each with a one-sentence reasoning) plus separate open questions, instead of guessing:
```

- [ ] **Step 2: Run the full test suite**

Run: `/c/Users/teddy/miniconda3/python.exe -m pytest -q`
Expected: PASS, all tests green (no test exercises this doc file, so this step is purely a final sanity check that nothing from Tasks 1-3 regressed anything else).

- [ ] **Step 3: Commit**

```bash
git add skills/living-evidence/SKILL.md
git commit -m "docs: describe intent-refine's multi-option output in the skill's AI-assist note"
```
