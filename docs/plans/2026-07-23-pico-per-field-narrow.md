# Per-Field PICO Narrow + Auto-Scroll Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the wizard's single whole-page "Narrow with AI" button with one button per PICO field (scoping the LLM call itself to that one component), merge a per-field narrow's result into the existing pending panel instead of replacing it, and auto-scroll to the next field's section after applying an option — all via HTML anchor fragments, no JavaScript.

**Architecture:** The `field` parameter threads top-down: `IntelligenceAgent.refine_picos` (Protocol) → `OpenRouterIntentRefiner.refine_picos` (adds a focus instruction to the LLM user message) → `refine_picos` (tools layer, defensively filters the result to just that field) → `webapp/routes/protocol.py`'s `_refine`/`protocol_narrow` (merges the field-scoped result into whatever was already pending) → `pico.html` (per-field buttons + `id`-anchored sections).

**Tech Stack:** Same as the shipped multi-option feature — Python/pytest (offline, injected fakes), FastAPI + Jinja2, no JavaScript.

**Design doc:** `docs/specs/2026-07-23-pico-per-field-narrow.md` (read this first for full rationale; this plan only shows the mechanics). Revises decision 4 ("one unified panel") of `docs/specs/2026-07-23-pico-narrow-multi-option.md`; everything else in that spec is unchanged.

**Branch:** Continue on the existing `pico-narrow-multi-option` branch (already has the multi-option feature committed, not yet merged to `main`).

---

## Task 1: Thread an optional `field` through `refine_picos` and the OpenRouter backend

**Files:**
- Modify: `src/living_evidence/agent/interfaces.py`
- Modify: `src/living_evidence/agent/openrouter_intent.py`
- Modify: `src/living_evidence/tools/intent/refine.py`
- Modify: `tests/test_intent_refine.py`
- Modify: `tests/webapp/test_protocol_wizard.py`

**Why `tests/webapp/test_protocol_wizard.py` is touched in this "tools/agent layer" task:** `refine_picos` (tools layer) will unconditionally call `agent.refine_picos(picos, research_question, field=field)` — passing `field` as a keyword even when it's `None`. Every existing fake refiner class across BOTH test files implements `refine_picos` with the OLD two-positional-argument signature (no `field` parameter at all), which would raise `TypeError: refine_picos() got an unexpected keyword argument 'field'` the moment this task lands, breaking currently-passing webapp tests even though this task doesn't touch any webapp *route* code. This task fixes those fake signatures (mechanical `field=None` addition only, no behavior change) so the full suite stays green throughout. The actual webapp *route* behavior (accepting a `narrow_field` form value, merging results) is Task 2's job.

- [ ] **Step 1: Write the failing tests**

In `tests/test_intent_refine.py`, first update the shared `_FakeAgent` class to accept and record `field`:

```python
class _FakeAgent:
    def __init__(self, out=None, exc=None):
        self._out, self._exc = out, exc
        self.received_field = "NOT_CALLED"

    def refine_picos(self, picos, rq, field=None):
        self.received_field = field
        if self._exc:
            raise self._exc
        return self._out
```

(This replaces the current `_FakeAgent` class, which has `def refine_picos(self, picos, rq):` with no `field` param and no `received_field` attribute. All 4 existing tests that use `_FakeAgent` — `test_agent_success_keeps_wellshaped_options_capped_at_three`, `test_agent_options_with_malformed_entries_are_dropped`, `test_agent_options_not_a_dict_is_empty`, `test_agent_unreachable_falls_back_to_deterministic` — call `refine_picos(..., agent=agent)` with no `field` kwarg, so they're unaffected by this signature change; leave their bodies untouched.)

Append these new tests to the same file (right after `test_agent_unreachable_falls_back_to_deterministic`):

```python
def test_field_scoped_call_forwards_field_and_filters_result():
    agent = _FakeAgent(out={
        "clarifying_questions": ["Ignored, not about population"],
        "options": {
            "population": [{"wording": "adults with T2D", "reasoning": "core condition"}],
            "intervention": [{"wording": "should be dropped", "reasoning": "not asked about"}],
        }})
    r = refine_picos({"population": "patients"}, "rq", agent=agent, field="population")
    assert agent.received_field == "population"
    assert list(r["options"].keys()) == ["population"]
    assert "intervention" not in r["options"]


def test_field_scoped_call_with_no_matching_field_in_response_is_empty():
    agent = _FakeAgent(out={"clarifying_questions": [], "options": {"intervention": [{"wording": "x"}]}})
    r = refine_picos({}, "rq", agent=agent, field="population")
    assert r["options"] == {}


def test_unscoped_call_passes_field_none():
    agent = _FakeAgent(out={"clarifying_questions": [], "options": {}})
    refine_picos({}, "rq", agent=agent)
    assert agent.received_field is None
```

Append these to the "OpenRouter backend" section (after `test_backend_unparseable_raises_unreachable`):

```python
def test_backend_field_scoped_message_includes_focus_instruction():
    from living_evidence.agent.openrouter_intent import OpenRouterIntentRefiner
    captured = {}

    def capture_post(url, headers, body):
        captured["body"] = json.loads(body)
        payload = {"choices": [{"message": {"content": json.dumps(
            {"clarifying_questions": [], "options": {}})}}]}
        return json.dumps(payload).encode()

    r = OpenRouterIntentRefiner("k", "m", post=capture_post)
    r.refine_picos({"population": "patients"}, "rq", field="population")
    user_message = captured["body"]["messages"][1]["content"]
    assert "Focus ONLY on the 'population' component" in user_message


def test_backend_unscoped_message_has_no_focus_instruction():
    from living_evidence.agent.openrouter_intent import OpenRouterIntentRefiner
    captured = {}

    def capture_post(url, headers, body):
        captured["body"] = json.loads(body)
        payload = {"choices": [{"message": {"content": json.dumps(
            {"clarifying_questions": [], "options": {}})}}]}
        return json.dumps(payload).encode()

    r = OpenRouterIntentRefiner("k", "m", post=capture_post)
    r.refine_picos({}, "rq")
    user_message = captured["body"]["messages"][1]["content"]
    assert "Focus ONLY" not in user_message
```

In `tests/webapp/test_protocol_wizard.py`, change the `refine_picos` signature in EACH of the following 4 inner fake classes from `def refine_picos(self, picos, research_question):` to `def refine_picos(self, picos, research_question, field=None):` — no other change to these test functions:
- `test_pico_step_shows_options_on_first_arrival_without_prefilling`'s `FakeRefiner`
- `test_pico_step_skips_auto_prefill_when_picos_already_set`'s `FakeRefiner`
- `test_narrow_with_ai_shows_multiple_options_and_apply_picks_one`'s `FakeRefiner`
- `test_pico_step_fails_open_when_refiner_unreachable`'s `FailingRefiner`

- [ ] **Step 2: Run to verify failure**

Run: `/c/Users/teddy/miniconda3/python.exe -m pytest tests/test_intent_refine.py -v`
Expected: FAIL — `refine_picos`/`OpenRouterIntentRefiner.refine_picos` don't accept/forward `field` yet.

- [ ] **Step 3: Update the `IntelligenceAgent` Protocol and `NotImplementedAgent`**

In `src/living_evidence/agent/interfaces.py`, replace:

```python
    def refine_picos(self, picos: dict[str, Any],
                     research_question: str) -> dict[str, Any]:
        """Return {clarifying_questions: [...], options: {facet: [{wording, reasoning}, ...]}}
        to sharpen a vague PICOS. Raise RefineUnreachable on failure (fail-open)."""
        ...
```

with:

```python
    def refine_picos(self, picos: dict[str, Any], research_question: str,
                     field: str | None = None) -> dict[str, Any]:
        """Return {clarifying_questions: [...], options: {facet: [{wording, reasoning}, ...]}}
        to sharpen a vague PICOS. When `field` is given, scope the call to that
        component alone. Raise RefineUnreachable on failure (fail-open)."""
        ...
```

And, further down in the same file, replace `NotImplementedAgent`'s copy:

```python
    def refine_picos(self, picos: dict[str, Any],
                     research_question: str) -> dict[str, Any]:
        raise NotImplementedError("refine_picos: implement in agent/<backend>/")
```

with:

```python
    def refine_picos(self, picos: dict[str, Any], research_question: str,
                     field: str | None = None) -> dict[str, Any]:
        raise NotImplementedError("refine_picos: implement in agent/<backend>/")
```

- [ ] **Step 4: Update `OpenRouterIntentRefiner.refine_picos`**

In `src/living_evidence/agent/openrouter_intent.py`, replace:

```python
    def refine_picos(self, picos: dict[str, Any],
                     research_question: str) -> dict[str, Any]:
        user = (
            f"Research question: {research_question or '(none given)'}\n\n"
            f"Current PICOS (JSON):\n{json.dumps(picos or {}, ensure_ascii=False)}\n\n"
            "Sharpen the underspecified components."
        )
```

with:

```python
    def refine_picos(self, picos: dict[str, Any], research_question: str,
                     field: str | None = None) -> dict[str, Any]:
        if field:
            user = (
                f"Research question: {research_question or '(none given)'}\n\n"
                f"Current PICOS (JSON):\n{json.dumps(picos or {}, ensure_ascii=False)}\n\n"
                f"Focus ONLY on the '{field}' component -- propose options for it alone. "
                "Do not include any other component in `options`, and only include a "
                f"clarifying question if it is specifically about '{field}'."
            )
        else:
            user = (
                f"Research question: {research_question or '(none given)'}\n\n"
                f"Current PICOS (JSON):\n{json.dumps(picos or {}, ensure_ascii=False)}\n\n"
                "Sharpen the underspecified components."
            )
```

(Everything below the `user = ...` block — payload construction, headers, the `_post` call, response parsing, error handling, the final return statement — is unchanged.)

- [ ] **Step 5: Update `refine_picos` (tools layer)**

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
```

with:

```python
def refine_picos(picos: dict[str, Any], research_question: str,
                 agent: Any | None = None, field: str | None = None) -> dict[str, Any]:
    """Advisory refine of a draft PICOS. Never writes; never raises for the caller.

    When `field` is given, scopes the call to that one PICOS component -- the
    agent is asked to focus on it, and the result's `options` is additionally
    filtered to that field alone (defensive: don't trust the agent to comply).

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
        out = agent.refine_picos(picos or {}, research_question or "", field=field)
    except RefineUnreachable as exc:
        result["note"] = f"LLM refiner unreachable ({exc}); deterministic flags only"
        return result
    cq = out.get("clarifying_questions") if isinstance(out, dict) else None
    opts = out.get("options") if isinstance(out, dict) else None
    result["clarifying_questions"] = [str(q) for q in cq] if isinstance(cq, list) else []
    options = _sanitize_options(opts)
    if field is not None:
        options = {field: options[field]} if field in options else {}
    result["options"] = options
    result["llm"] = True
    return result
```

(`_sanitize_options` itself is unchanged.)

- [ ] **Step 6: Run to verify all tests pass**

Run: `/c/Users/teddy/miniconda3/python.exe -m pytest tests/test_intent_refine.py -v`
Expected: PASS (all tests — the existing ones unaffected, plus the 5 new ones from Step 1).

Run: `/c/Users/teddy/miniconda3/python.exe -m pytest -q`
Expected: PASS, 0 failures — the mechanical `field=None` additions to the webapp fakes keep the full suite green even though the webapp's *routes* haven't changed yet.

- [ ] **Step 7: Commit**

```bash
git add src/living_evidence/agent/interfaces.py \
        src/living_evidence/agent/openrouter_intent.py \
        src/living_evidence/tools/intent/refine.py \
        tests/test_intent_refine.py \
        tests/webapp/test_protocol_wizard.py
git commit -m "agent/tools: thread an optional field param through refine_picos for scoped narrowing"
```

---

## Task 2: Webapp route — `narrow_field` + merge-not-replace

**Files:**
- Modify: `src/living_evidence/webapp/routes/protocol.py`
- Modify: `tests/webapp/test_protocol_wizard.py`

This task only changes the ROUTE layer, tested by POSTing directly to `/protocol/narrow` with a `narrow_field` form value — it does not require the template to have a per-field button yet (that's Task 3). The existing template already renders whatever `narrow.options[f]` it's given per field, so a field-scoped `narrow_result` displays correctly with zero template changes.

- [ ] **Step 1: Write the failing tests**

Append to `tests/webapp/test_protocol_wizard.py`:

```python
def test_narrow_scoped_to_one_field_forwards_field_and_merges_with_pending(app_client, monkeypatch):
    """Narrowing intervention while population already has a pending option
    (carried as hidden fields, as a real browser submission would) must (a)
    call the refiner with field='intervention', and (b) leave population's
    pending option intact in the response -- merge, not replace."""
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    config_path.write_text(json.dumps({"openrouter_api_key": "k"}), encoding="utf-8")

    received = []

    class FakeRefiner:
        def __init__(self, api_key, model, post=None):
            pass

        def refine_picos(self, picos, research_question, field=None):
            received.append(field)
            if field == "intervention":
                return {"clarifying_questions": [],
                        "options": {"intervention": [
                            {"wording": "semaglutide", "reasoning": "named agent"}]}}
            return {"clarifying_questions": [], "options": {}}

    import living_evidence.webapp.routes.protocol as protocol_mod
    monkeypatch.setattr(protocol_mod, "OpenRouterIntentRefiner", FakeRefiner)

    r = client.post("/store/demo/protocol/narrow", data={
        "narrow_field": "intervention",
        "research_question": ANSWERS["research_question"],
        **{f: ANSWERS[f] for f in PICO_FIELDS},
        "option_population_0_wording": "adults with type 2 diabetes",
        "option_population_0_reasoning": "core condition",
    })
    assert r.status_code == 200
    assert received == ["intervention"]
    assert "semaglutide" in r.text
    assert _extract_hidden(r.text, "option_population_0_wording") == "adults with type 2 diabetes"


def test_narrow_unscoped_still_replaces_whole_panel(app_client, monkeypatch):
    """No narrow_field (the confirm-page entry point's shape) behaves exactly
    as before this change: a fresh whole-PICOS call replaces everything."""
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    config_path.write_text(json.dumps({"openrouter_api_key": "k"}), encoding="utf-8")

    class FakeRefiner:
        def __init__(self, api_key, model, post=None):
            pass

        def refine_picos(self, picos, research_question, field=None):
            assert field is None
            return {"clarifying_questions": ["Fresh question"],
                    "options": {"outcome": [{"wording": "fresh outcome", "reasoning": "r"}]}}

    import living_evidence.webapp.routes.protocol as protocol_mod
    monkeypatch.setattr(protocol_mod, "OpenRouterIntentRefiner", FakeRefiner)

    r = client.post("/store/demo/protocol/narrow", data={
        "research_question": ANSWERS["research_question"],
        **{f: ANSWERS[f] for f in PICO_FIELDS},
        "option_population_0_wording": "stale, should be gone",
    })
    assert r.status_code == 200
    assert "fresh outcome" in r.text
    assert "stale, should be gone" not in r.text
```

- [ ] **Step 2: Run to verify failure**

Run: `/c/Users/teddy/miniconda3/python.exe -m pytest tests/webapp/test_protocol_wizard.py -v -k "narrow_scoped_to_one_field or narrow_unscoped_still_replaces"`
Expected: FAIL — `protocol_narrow` doesn't read `narrow_field` yet, so the fake refiner's `field=None` assertion in the second test currently passes (no scoping exists yet) but the first test's `received == ["intervention"]` assertion fails, and the merge behavior doesn't exist.

- [ ] **Step 3: Update `_refine` to accept `field`**

In `src/living_evidence/webapp/routes/protocol.py`, replace:

```python
def _refine(request: Request, picos: dict, research_question: str) -> dict:
    agent, _ = _refiner(request)
    return refine_picos(picos, research_question, agent=agent)
```

with:

```python
def _refine(request: Request, picos: dict, research_question: str,
            field: str | None = None) -> dict:
    agent, _ = _refiner(request)
    return refine_picos(picos, research_question, agent=agent, field=field)
```

- [ ] **Step 4: Rewrite `protocol_narrow`**

Replace:

```python
@router.post("/store/{slug}/protocol/narrow")
async def protocol_narrow(request: Request, slug: str):
    _store_dir(request, slug)
    form = await request.form()
    answers = {k: v for k, v in form.items()}
    research_question = answers.get("research_question", "")
    picos = {f: answers.get(f, "") for f in PICO_FIELDS}
    narrow_result = _refine(request, picos, research_question)
    return _render_step(request, slug, "pico", answers, narrow_result=narrow_result)
```

with:

```python
@router.post("/store/{slug}/protocol/narrow")
async def protocol_narrow(request: Request, slug: str):
    _store_dir(request, slug)
    form = await request.form()
    narrow_field = form.get("narrow_field") or None
    answers = {k: v for k, v in form.items() if k != "narrow_field"}
    research_question = answers.get("research_question", "")
    picos = {f: answers.get(f, "") for f in PICO_FIELDS}
    if narrow_field is None:
        # Whole-PICOS call (the confirm-page entry point, or any caller that
        # doesn't scope to one field) -- fresh call, full replace, as before.
        narrow_result = _refine(request, picos, research_question)
    else:
        # Scoped to one field -- merge into whatever was already pending for
        # OTHER fields, rather than discarding it.
        existing = _narrow_from_form(form) or {"clarifying_questions": [], "options": {}, "note": None}
        fresh = _refine(request, picos, research_question, field=narrow_field)
        merged_options = dict(existing["options"])
        if narrow_field in fresh.get("options", {}):
            merged_options[narrow_field] = fresh["options"][narrow_field]
        else:
            merged_options.pop(narrow_field, None)
        merged_questions = list(existing["clarifying_questions"])
        for q in fresh.get("clarifying_questions", []):
            if q not in merged_questions:
                merged_questions.append(q)
        narrow_result = {"clarifying_questions": merged_questions, "options": merged_options,
                         "note": fresh.get("note") or existing.get("note")}
    return _render_step(request, slug, "pico", answers, narrow_result=narrow_result)
```

- [ ] **Step 5: Run to verify these tests pass, then the full file**

Run: `/c/Users/teddy/miniconda3/python.exe -m pytest tests/webapp/test_protocol_wizard.py -v`
Expected: PASS (all tests, including the 2 new ones).

Run: `/c/Users/teddy/miniconda3/python.exe -m pytest -q`
Expected: PASS, 0 failures.

- [ ] **Step 6: Commit**

```bash
git add src/living_evidence/webapp/routes/protocol.py tests/webapp/test_protocol_wizard.py
git commit -m "webapp: scope /protocol/narrow to one field, merging into existing pending options"
```

---

## Task 3: Template — per-field buttons + anchor-based auto-scroll

**Files:**
- Modify: `src/living_evidence/webapp/templates/protocol/pico.html`
- Modify: `tests/webapp/test_protocol_wizard.py`

**IMPORTANT:** Read the current content of `src/living_evidence/webapp/templates/protocol/pico.html` before editing — the code below replaces the whole file, so match against the actual current content precisely (whitespace may differ slightly).

- [ ] **Step 1: Write the failing tests**

Append to `tests/webapp/test_protocol_wizard.py`:

```python
def test_pico_page_has_per_field_narrow_buttons_and_section_anchors(app_client):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    r = client.post("/store/demo/protocol",
                    data={"step": "research_question", "research_question": ANSWERS["research_question"]})
    assert r.status_code == 200
    for f in PICO_FIELDS:
        assert f'id="section-{f}"' in r.text
        assert f'name="narrow_field" value="{f}"' in r.text
        assert f'formaction="/store/demo/protocol/narrow#section-{f}"' in r.text
    assert 'id="pico-actions"' in r.text
    assert ">Narrow with AI<" not in r.text  # the old whole-page button is gone
    assert "Narrow this with AI" in r.text


def test_apply_button_anchors_to_next_field_section(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    config_path.write_text(json.dumps({"openrouter_api_key": "k"}), encoding="utf-8")

    class FakeRefiner:
        def __init__(self, api_key, model, post=None):
            pass

        def refine_picos(self, picos, research_question, field=None):
            return {"clarifying_questions": [],
                    "options": {"population": [{"wording": "adults with T2D", "reasoning": "r"}],
                                "study_design": [{"wording": "RCT only", "reasoning": "r"}]}}

    import living_evidence.webapp.routes.protocol as protocol_mod
    monkeypatch.setattr(protocol_mod, "OpenRouterIntentRefiner", FakeRefiner)

    r = client.post("/store/demo/protocol",
                    data={"step": "research_question", "research_question": ANSWERS["research_question"]})
    assert r.status_code == 200
    # population's apply button points at the NEXT field (intervention).
    assert 'formaction="/store/demo/protocol/pico/apply#section-intervention"' in r.text
    # study_design is the LAST field -- its apply button points at the actions row.
    assert 'formaction="/store/demo/protocol/pico/apply#pico-actions"' in r.text
```

- [ ] **Step 2: Run to verify failure**

Run: `/c/Users/teddy/miniconda3/python.exe -m pytest tests/webapp/test_protocol_wizard.py -v -k "per_field_narrow_buttons or apply_button_anchors"`
Expected: FAIL — the template doesn't have section ids, per-field buttons, or anchored `formaction`s yet.

- [ ] **Step 3: Rewrite `pico.html`**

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
    {# Capture the outer field index into a plain variable before the nested
       options loop below starts -- Jinja's `loop` always refers to the
       innermost active `for`, so `loop.index0` inside that inner loop would
       otherwise silently shadow this one. #}
    {% set field_idx = loop.index0 %}
    {% set next_anchor = 'section-' + pico_fields[field_idx + 1] if field_idx + 1 < pico_fields|length else 'pico-actions' %}
    <div class="row" id="section-{{ f }}" style="flex-direction:column;align-items:stretch;padding:12px 0">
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
                formaction="/store/{{ slug }}/protocol/pico/apply#{{ next_anchor }}">Use this wording</button>
      </div>
      {% endfor %}
      {% endif %}
      <textarea name="{{ f }}">{{ answers.get(f, "") }}</textarea>
      <div class="actions">
        <button type="submit" name="narrow_field" value="{{ f }}" class="secondary"
                formaction="/store/{{ slug }}/protocol/narrow#section-{{ f }}">Narrow this with AI</button>
      </div>
    </div>
    {% endfor %}
    <div class="actions" id="pico-actions">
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

- [ ] **Step 4: Run the full test file, then the full suite**

Run: `/c/Users/teddy/miniconda3/python.exe -m pytest tests/webapp/test_protocol_wizard.py -v`
Expected: PASS (all tests — the 2 new ones from Step 1, plus every existing test in the file. In particular, re-check `test_narrow_with_ai_shows_multiple_options_and_apply_picks_one` and `test_confirm_page_has_refine_pico_button` carefully: neither asserts on the OLD whole-page "Narrow with AI" button text, so removing it shouldn't break them — but if either fails, read the failure closely before assuming it's unrelated).

Run: `/c/Users/teddy/miniconda3/python.exe -m pytest -q`
Expected: PASS, 0 failures.

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/webapp/templates/protocol/pico.html tests/webapp/test_protocol_wizard.py
git commit -m "webapp: per-field Narrow with AI buttons + anchor-based auto-scroll to next section"
```
