# Web UI — LLM-Assisted PICO Definition Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Collapse the protocol wizard's five PICO steps into one page, auto pre-fill PICO/study design from the research question via `refine_picos`/`OpenRouterIntentRefiner`, let the user narrow the whole PICO block with AI on demand, and add a "Refine PICO with AI" entry point at the end of the wizard that keeps the drafted search query and inclusion/exclusion criteria in sync.

**Architecture:** All changes live in `src/living_evidence/webapp/routes/protocol.py` and `src/living_evidence/webapp/templates/protocol/*`. No schema, agent, or CLI change — `refine_picos` (tools layer, already fail-open) and `OpenRouterIntentRefiner` (agent layer) are reused exactly as the CLI's `intent-refine` command already uses them. AI-origin state (which fields hold unedited AI wording) is tracked with hidden `orig_<field>` inputs compared server-side at render time — no JavaScript anywhere in this app.

**Tech Stack:** FastAPI + Jinja2 (existing `webapp` app), pytest + `fastapi.testclient.TestClient` (existing `tests/webapp` conventions, no network — LLM classes monkeypatched with fakes).

**Design doc:** `docs/specs/2026-07-22-webui-ai-pico-assist.md` (read this first — it has the full rationale and decision log; this plan only shows the mechanics).

---

## Task 1: Collapse the wizard to a single combined PICO step

**Files:**
- Modify: `src/living_evidence/webapp/routes/protocol.py`
- Create: `src/living_evidence/webapp/templates/protocol/pico.html`
- Delete: `src/living_evidence/webapp/templates/protocol/pico_field.html`
- Modify: `src/living_evidence/webapp/templates/protocol/research_question.html`
- Modify: `tests/webapp/test_protocol_wizard.py`

This task only restructures the step model (5 steps instead of 8, one page for all five PICO fields) with **no LLM behavior yet** — that lands in Tasks 2–4. Existing tests are rewritten to match the new single-page shape first (red), then the code changes make them pass (green).

- [ ] **Step 1: Rewrite the three existing tests for the 5-step wizard**

Replace the full contents of `tests/webapp/test_protocol_wizard.py` with:

```python
import json
import re

ANSWERS = {
    "research_question": "Does drug X affect outcome Y?",
    "population": "adults with condition Z",
    "intervention": "drug X",
    "comparator": "placebo",
    "outcome": "outcome Y",
    "study_design": "RCT",
}

PICO_FIELDS = ["population", "intervention", "comparator", "outcome", "study_design"]


def _extract_textarea(html: str, name: str) -> str:
    m = re.search(rf'name="{name}">([^<]*)</textarea>', html)
    return m.group(1) if m else ""


def _pico_answers() -> dict:
    return {"step": "pico", "research_question": ANSWERS["research_question"],
            **{f: ANSWERS[f] for f in PICO_FIELDS}}


def test_wizard_walks_all_steps_and_persists_protocol_fallback_path(app_client):
    """No openrouter_api_key configured -> query/criteria drafting falls back
    to the deterministic templates, and the whole walk still completes."""
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})

    r = client.post("/store/demo/protocol",
                    data={"step": "research_question", "research_question": ANSWERS["research_question"]})
    assert r.status_code == 200 and "PICO" in r.text

    pico_answers = _pico_answers()
    r = client.post("/store/demo/protocol", data=pico_answers)
    assert r.status_code == 200 and "Search query" in r.text
    query_text = _extract_textarea(r.text, "query_text")
    assert query_text  # fallback drafted something non-empty

    accumulated = {k: v for k, v in pico_answers.items() if k != "step"}
    accumulated["query_text"] = query_text
    r = client.post("/store/demo/protocol", data={"step": "query", **accumulated})
    assert r.status_code == 200 and "Inclusion" in r.text
    inclusion = _extract_textarea(r.text, "inclusion")
    exclusion = _extract_textarea(r.text, "exclusion")
    assert inclusion and exclusion
    accumulated["inclusion"] = inclusion
    accumulated["exclusion"] = exclusion
    accumulated["scope_string"] = "edited scope paragraph"

    r = client.post("/store/demo/protocol", data={"step": "criteria", **accumulated})
    assert r.status_code == 200 and "Confirm" in r.text

    r = client.post("/store/demo/protocol/confirm", data=accumulated, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/store/demo"

    state = json.loads((stores_root / "demo" / "state.json").read_text(encoding="utf-8"))
    protocol = state["protocol"]
    assert protocol["research_question"] == ANSWERS["research_question"]
    assert protocol["picos"]["intervention"] == "drug X"
    assert protocol["scope_string"] == "edited scope paragraph"
    assert protocol["version"] == 1
    assert state["query"] == query_text


def test_wizard_uses_llm_drafter_when_openrouter_key_configured(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    config_path.write_text(json.dumps({"openrouter_api_key": "k"}), encoding="utf-8")

    class FakeDrafter:
        def __init__(self, api_key, model, post=None):
            pass

        def draft_query(self, research_question, picos):
            return "LLM DRAFTED QUERY"

        def draft_criteria(self, research_question, picos):
            return {"inclusion": ["llm rule 1"], "exclusion": ["llm exclusion 1"],
                    "scope_string": "llm scope"}

    import living_evidence.webapp.routes.protocol as protocol_mod
    monkeypatch.setattr(protocol_mod, "OpenRouterProtocolDrafter", FakeDrafter)

    pico_answers = _pico_answers()
    r = client.post("/store/demo/protocol", data=pico_answers)
    assert "LLM DRAFTED QUERY" in r.text

    accumulated = {k: v for k, v in pico_answers.items() if k != "step"}
    accumulated["query_text"] = "LLM DRAFTED QUERY"
    r = client.post("/store/demo/protocol", data={"step": "query", **accumulated})
    assert "llm rule 1" in r.text and "llm scope" in r.text


def test_wizard_prefills_from_existing_protocol_on_edit(app_client):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    pico_answers = _pico_answers()
    r = client.post("/store/demo/protocol", data=pico_answers)
    accumulated = {k: v for k, v in pico_answers.items() if k != "step"}
    accumulated["query_text"] = _extract_textarea(r.text, "query_text")
    r = client.post("/store/demo/protocol", data={"step": "query", **accumulated})
    accumulated["inclusion"] = _extract_textarea(r.text, "inclusion")
    accumulated["exclusion"] = _extract_textarea(r.text, "exclusion")
    accumulated["scope_string"] = "final scope"
    client.post("/store/demo/protocol/confirm", data=accumulated)

    r = client.get("/store/demo/protocol")
    assert ANSWERS["research_question"] in r.text
```

- [ ] **Step 2: Run the tests to verify they fail against the current 8-step code**

Run: `pytest tests/webapp/test_protocol_wizard.py -v`
Expected: FAIL — the current code still expects one PICO field per POST (`STEPS.index(current)` mismatches, or `"Population"`/`"PICO"` text assertions fail because `pico_field.html` renders one field at a time).

- [ ] **Step 3: Collapse `STEPS` and simplify `_render_step`**

In `src/living_evidence/webapp/routes/protocol.py`, replace:

```python
PICO_FIELDS = ["population", "intervention", "comparator", "outcome", "study_design"]
STEPS = ["research_question", *PICO_FIELDS, "query", "criteria", "confirm"]
```

with:

```python
PICO_FIELDS = ["population", "intervention", "comparator", "outcome", "study_design"]
STEPS = ["research_question", "pico", "query", "criteria", "confirm"]
```

Replace the `_render_step` function:

```python
def _render_step(request: Request, slug: str, step: str, answers: dict, error: str | None = None):
    template = "protocol/pico_field.html" if step in FIELD_META else f"protocol/{step}.html"
    ctx = {"slug": slug, "active": "protocol", "step": step, "steps": STEPS,
           "step_no": STEPS.index(step) + 1, "total_steps": len(STEPS), "answers": answers,
           "field": FIELD_META.get(step), "import_error": error}
    return request.app.state.templates.TemplateResponse(request, template, ctx)
```

with:

```python
def _render_step(request: Request, slug: str, step: str, answers: dict, error: str | None = None):
    ctx = {"slug": slug, "active": "protocol", "step": step, "steps": STEPS,
           "step_no": STEPS.index(step) + 1, "total_steps": len(STEPS), "answers": answers,
           "pico_fields": PICO_FIELDS, "field_meta": FIELD_META, "import_error": error}
    return request.app.state.templates.TemplateResponse(request, f"protocol/{step}.html", ctx)
```

`protocol_step`, `protocol_import`, and `protocol_confirm` are unchanged in this task — `protocol_step`'s existing logic already advances by `STEPS.index(current) + 1`, which now naturally goes `research_question -> pico -> query -> criteria -> confirm` with no code change, since all five PICO field values still arrive in the same POST body keyed by field name.

- [ ] **Step 4: Create `protocol/pico.html`**

Create `src/living_evidence/webapp/templates/protocol/pico.html`:

```html
{% extends "base.html" %}
{% block content %}
<div class="step">Step {{ step_no }} of {{ total_steps }} &middot; Protocol setup &middot; PICO</div>
<div class="card">
  <form method="post" action="/store/{{ slug }}/protocol">
    <input type="hidden" name="step" value="pico">
    {% for k, v in answers.items() if k not in pico_fields %}
    <input type="hidden" name="{{ k }}" value="{{ v }}">
    {% endfor %}
    {% for f in pico_fields %}
    <div class="row" style="flex-direction:column;align-items:stretch;padding:12px 0">
      <h3>{{ loop.index }}. {{ field_meta[f].label }}</h3>
      <p class="muted small">{{ field_meta[f].hint }}</p>
      <textarea name="{{ f }}">{{ answers.get(f, "") }}</textarea>
    </div>
    {% endfor %}
    <div class="actions">
      <button type="submit">Next: Search query</button>
    </div>
  </form>
</div>
{% endblock %}
```

- [ ] **Step 5: Delete the old per-field template**

```bash
git rm src/living_evidence/webapp/templates/protocol/pico_field.html
```

- [ ] **Step 6: Update the research-question page's forward button label**

In `src/living_evidence/webapp/templates/protocol/research_question.html`, replace:

```html
    <div class="actions"><button type="submit">Next: Population</button></div>
```

with:

```html
    <div class="actions"><button type="submit">Next: PICO</button></div>
```

- [ ] **Step 7: Run the tests to verify they pass**

Run: `pytest tests/webapp/test_protocol_wizard.py -v`
Expected: PASS (3 tests)

- [ ] **Step 8: Commit**

```bash
git add src/living_evidence/webapp/routes/protocol.py \
        src/living_evidence/webapp/templates/protocol/pico.html \
        src/living_evidence/webapp/templates/protocol/research_question.html \
        tests/webapp/test_protocol_wizard.py
git commit -m "webapp: collapse protocol wizard PICO steps into one combined page"
```

(the `pico_field.html` deletion from Step 5 is already staged by `git rm`, so it's included automatically)

---

## Task 2: Auto pre-fill PICO from the research question via `refine_picos`

**Files:**
- Modify: `src/living_evidence/webapp/routes/protocol.py`
- Modify: `src/living_evidence/webapp/templates/protocol/pico.html`
- Modify: `tests/webapp/test_protocol_wizard.py`

- [ ] **Step 1: Write the failing tests**

Append to `tests/webapp/test_protocol_wizard.py`:

```python
def test_pico_step_auto_prefills_from_llm_when_key_configured(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    config_path.write_text(json.dumps({"openrouter_api_key": "k"}), encoding="utf-8")

    class FakeRefiner:
        def __init__(self, api_key, model, post=None):
            pass

        def refine_picos(self, picos, research_question):
            return {"clarifying_questions": ["Which agent class?"],
                    "suggestions": {"population": "adults with type 2 diabetes",
                                    "intervention": "GLP-1 receptor agonist use"}}

    import living_evidence.webapp.routes.protocol as protocol_mod
    monkeypatch.setattr(protocol_mod, "OpenRouterIntentRefiner", FakeRefiner)

    r = client.post("/store/demo/protocol",
                    data={"step": "research_question", "research_question": ANSWERS["research_question"]})
    assert r.status_code == 200
    assert "adults with type 2 diabetes" in r.text
    assert "GLP-1 receptor agonist use" in r.text
    assert "AI suggested" in r.text
    assert "AI-drafted" in r.text
    assert "Which agent class?" in r.text


def test_pico_step_skips_auto_prefill_when_picos_already_set(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    config_path.write_text(json.dumps({"openrouter_api_key": "k"}), encoding="utf-8")

    calls = []

    class FakeRefiner:
        def __init__(self, api_key, model, post=None):
            pass

        def refine_picos(self, picos, research_question):
            calls.append((picos, research_question))
            return {"clarifying_questions": [], "suggestions": {}}

    import living_evidence.webapp.routes.protocol as protocol_mod
    monkeypatch.setattr(protocol_mod, "OpenRouterIntentRefiner", FakeRefiner)

    r = client.post("/store/demo/protocol", data={
        "step": "research_question", "research_question": ANSWERS["research_question"],
        **{f: ANSWERS[f] for f in PICO_FIELDS},
    })
    assert r.status_code == 200
    assert not calls  # refiner never called -- PICOS already filled in
```

- [ ] **Step 2: Run to verify failure**

Run: `pytest tests/webapp/test_protocol_wizard.py::test_pico_step_auto_prefills_from_llm_when_key_configured -v`
Expected: FAIL — `OpenRouterIntentRefiner` does not exist yet in `protocol_mod` (AttributeError from `monkeypatch.setattr`), and no auto-prefill happens.

- [ ] **Step 3: Add the refiner imports and helpers**

In `src/living_evidence/webapp/routes/protocol.py`, add to the imports:

```python
from living_evidence.agent.openrouter_intent import OpenRouterIntentRefiner
from living_evidence.tools.intent.refine import refine_picos
```

Add these constants and helper right after `FIELD_META`:

```python
_PICO_SCRATCH_PREFIXES = ("orig_",)
_PICO_SCRATCH_KEYS: tuple[str, ...] = ()


def _drop_pico_scratch(answers: dict) -> dict:
    """Strip the pico page's own bookkeeping fields before they leak into
    later wizard steps (query/criteria/confirm carry every unrecognized
    answer forward as a hidden field)."""
    return {k: v for k, v in answers.items()
            if not k.startswith(_PICO_SCRATCH_PREFIXES) and k not in _PICO_SCRATCH_KEYS}
```

Add `_refiner`/`_refine` right after `_drafter` (mirrors it exactly, per the CLI's `intent-refine` model resolution):

```python
def _refiner(request: Request) -> tuple[OpenRouterIntentRefiner | None, dict]:
    cfg = _config(request)
    api_key = cfg.get("openrouter_api_key")
    if not api_key:
        return None, cfg
    models_cfg = cfg.get("models", {})
    model = models_cfg.get("intent") or models_cfg.get("classify") or "anthropic/claude-sonnet-4.6"
    return OpenRouterIntentRefiner(api_key, model), cfg


def _refine(request: Request, picos: dict, research_question: str) -> dict:
    agent, _ = _refiner(request)
    return refine_picos(picos, research_question, agent=agent)
```

- [ ] **Step 4: Update `_render_step` to accept and pass through `narrow_result`**

Replace the `_render_step` function (from Task 1) with:

```python
def _render_step(request: Request, slug: str, step: str, answers: dict,
                  error: str | None = None, narrow_result: dict | None = None):
    ctx = {"slug": slug, "active": "protocol", "step": step, "steps": STEPS,
           "step_no": STEPS.index(step) + 1, "total_steps": len(STEPS), "answers": answers,
           "pico_fields": PICO_FIELDS, "field_meta": FIELD_META,
           "narrow": narrow_result, "import_error": error}
    return request.app.state.templates.TemplateResponse(request, f"protocol/{step}.html", ctx)
```

- [ ] **Step 5: Wire auto pre-fill into `protocol_step`**

Replace `protocol_step`'s body:

```python
@router.post("/store/{slug}/protocol")
async def protocol_step(request: Request, slug: str):
    _store_dir(request, slug)  # 404s if the store doesn't exist
    form = await request.form()
    current = form.get("step", "research_question")
    answers = {k: v for k, v in form.items() if k != "step"}
    next_step = STEPS[STEPS.index(current) + 1]

    picos = {f: answers.get(f) for f in PICO_FIELDS}
    research_question = answers.get("research_question", "")
    # Only auto-draft when the field isn't already filled in -- an imported
    # protocol.json (see protocol_import below) already carries real
    # inclusion/exclusion/scope_string, and drafting would clobber it.
    if next_step == "query" and not answers.get("query_text"):
        answers["query_text"] = _draft_query(request, research_question, picos)
    elif next_step == "criteria" and not answers.get("inclusion"):
        criteria = _draft_criteria(request, research_question, picos)
        answers["inclusion"] = "\n".join(criteria["inclusion"])
        answers["exclusion"] = "\n".join(criteria["exclusion"])
        answers["scope_string"] = criteria["scope_string"]

    return _render_step(request, slug, next_step, answers)
```

with:

```python
@router.post("/store/{slug}/protocol")
async def protocol_step(request: Request, slug: str):
    _store_dir(request, slug)  # 404s if the store doesn't exist
    form = await request.form()
    current = form.get("step", "research_question")
    answers = {k: v for k, v in form.items() if k != "step"}
    if current == "pico":
        answers = _drop_pico_scratch(answers)
    next_step = STEPS[STEPS.index(current) + 1]

    picos = {f: answers.get(f) for f in PICO_FIELDS}
    research_question = answers.get("research_question", "")
    if next_step == "pico" and research_question and not any(picos.values()):
        narrow_result = _refine(request, {}, research_question)
        for field, suggestion in narrow_result.get("suggestions", {}).items():
            answers[field] = suggestion
            answers[f"orig_{field}"] = suggestion
        return _render_step(request, slug, next_step, answers, narrow_result=narrow_result)
    # Only auto-draft when the field isn't already filled in -- an imported
    # protocol.json (see protocol_import below) already carries real
    # inclusion/exclusion/scope_string, and drafting would clobber it.
    if next_step == "query" and not answers.get("query_text"):
        answers["query_text"] = _draft_query(request, research_question, picos)
    elif next_step == "criteria" and not answers.get("inclusion"):
        criteria = _draft_criteria(request, research_question, picos)
        answers["inclusion"] = "\n".join(criteria["inclusion"])
        answers["exclusion"] = "\n".join(criteria["exclusion"])
        answers["scope_string"] = criteria["scope_string"]

    return _render_step(request, slug, next_step, answers)
```

- [ ] **Step 6: Update `pico.html` with AI-origin banner, tags, and `orig_` tracking**

Replace `src/living_evidence/webapp/templates/protocol/pico.html` with:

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
  <p class="small"><strong>Clarifying questions:</strong></p>
  <ul class="plain small">
    {% for q in narrow.clarifying_questions %}
    <li>&bull; {{ q }}</li>
    {% endfor %}
  </ul>
  {% endif %}
  <form method="post" action="/store/{{ slug }}/protocol">
    <input type="hidden" name="step" value="pico">
    {% for k, v in answers.items() if k not in pico_fields and not k.startswith('orig_') %}
    <input type="hidden" name="{{ k }}" value="{{ v }}">
    {% endfor %}
    {% for f in pico_fields %}
    <input type="hidden" name="orig_{{ f }}" value="{{ answers.get('orig_' + f, '') }}">
    {% endfor %}
    {% for f in pico_fields %}
    <div class="row" style="flex-direction:column;align-items:stretch;padding:12px 0">
      <h3>{{ loop.index }}. {{ field_meta[f].label }}</h3>
      <p class="muted small">{{ field_meta[f].hint }}</p>
      {% if answers.get(f) and answers.get(f) == answers.get('orig_' + f) %}
      <span class="badge b-done" style="align-self:flex-start">AI suggested</span>
      {% endif %}
      <textarea name="{{ f }}">{{ answers.get(f, "") }}</textarea>
    </div>
    {% endfor %}
    <div class="actions">
      <button type="submit">Next: Search query</button>
    </div>
  </form>
</div>
{% endblock %}
```

- [ ] **Step 7: Run the tests to verify they pass**

Run: `pytest tests/webapp/test_protocol_wizard.py -v`
Expected: PASS (5 tests)

- [ ] **Step 8: Commit**

```bash
git add src/living_evidence/webapp/routes/protocol.py \
        src/living_evidence/webapp/templates/protocol/pico.html \
        tests/webapp/test_protocol_wizard.py
git commit -m "webapp: auto pre-fill PICO from the research question via refine_picos"
```

---

## Task 3: "Narrow with AI" whole-block action + per-field apply

**Files:**
- Modify: `src/living_evidence/webapp/routes/protocol.py`
- Modify: `src/living_evidence/webapp/templates/protocol/pico.html`
- Modify: `tests/webapp/test_protocol_wizard.py`

- [ ] **Step 1: Write the failing tests**

Append to `tests/webapp/test_protocol_wizard.py`:

```python
def test_narrow_with_ai_shows_suggestions_and_apply_updates_one_field(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    config_path.write_text(json.dumps({"openrouter_api_key": "k"}), encoding="utf-8")

    class FakeRefiner:
        def __init__(self, api_key, model, post=None):
            pass

        def refine_picos(self, picos, research_question):
            return {"clarifying_questions": ["Which comparator?"],
                    "suggestions": {"comparator": "non-use or usual care"}}

    import living_evidence.webapp.routes.protocol as protocol_mod
    monkeypatch.setattr(protocol_mod, "OpenRouterIntentRefiner", FakeRefiner)

    base = {"return_to": "forward", "research_question": ANSWERS["research_question"],
            "population": ANSWERS["population"], "intervention": ANSWERS["intervention"],
            "comparator": "any", "outcome": ANSWERS["outcome"], "study_design": ANSWERS["study_design"]}

    r = client.post("/store/demo/protocol/narrow", data=base)
    assert r.status_code == 200
    assert "Which comparator?" in r.text
    assert "non-use or usual care" in r.text
    assert "Use this wording" in r.text

    r = client.post("/store/demo/protocol/pico/apply", data={
        **base, "field": "comparator", "suggestion_comparator": "non-use or usual care",
    })
    assert r.status_code == 200
    assert "AI suggested" in r.text
    assert _extract_textarea(r.text, "comparator") == "non-use or usual care"


def test_pico_apply_rejects_unknown_field(app_client):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    r = client.post("/store/demo/protocol/pico/apply", data={"field": "not_a_field"})
    assert r.status_code == 400
```

- [ ] **Step 2: Run to verify failure**

Run: `pytest tests/webapp/test_protocol_wizard.py::test_narrow_with_ai_shows_suggestions_and_apply_updates_one_field -v`
Expected: FAIL — `404 Not Found` (`/protocol/narrow` and `/protocol/pico/apply` don't exist yet).

- [ ] **Step 3: Extend the scratch-key set and add `_narrow_from_form`**

Replace the constants added in Task 2:

```python
_PICO_SCRATCH_PREFIXES = ("orig_",)
_PICO_SCRATCH_KEYS: tuple[str, ...] = ()
```

with:

```python
_PICO_SCRATCH_PREFIXES = ("orig_", "suggestion_")
_PICO_SCRATCH_KEYS: tuple[str, ...] = ("narrow_note", "narrow_question", "field", "return_to")
```

Add this helper right after `_refine`:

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

- [ ] **Step 4: Add the `narrow` and `pico/apply` routes**

Add after `protocol_step`:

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


@router.post("/store/{slug}/protocol/pico/apply")
async def protocol_pico_apply(request: Request, slug: str):
    _store_dir(request, slug)
    form = await request.form()
    field = form.get("field")
    if field not in PICO_FIELDS:
        raise HTTPException(400, f"unknown PICO field {field!r}")
    suggestion = form.get(f"suggestion_{field}", "")
    answers = {k: v for k, v in form.items() if k != "field"}
    answers[field] = suggestion
    answers[f"orig_{field}"] = suggestion
    narrow_result = _narrow_from_form(form)
    return _render_step(request, slug, "pico", answers, narrow_result=narrow_result)
```

- [ ] **Step 5: Add the "Narrow with AI" button and per-field suggestion box to `pico.html`**

In `src/living_evidence/webapp/templates/protocol/pico.html`, replace the hidden-field loop:

```html
    {% for k, v in answers.items() if k not in pico_fields and not k.startswith('orig_') %}
    <input type="hidden" name="{{ k }}" value="{{ v }}">
    {% endfor %}
    {% for f in pico_fields %}
    <input type="hidden" name="orig_{{ f }}" value="{{ answers.get('orig_' + f, '') }}">
    {% endfor %}
```

with:

```html
    <input type="hidden" name="return_to" value="{{ answers.get('return_to', 'forward') }}">
    {% for k, v in answers.items() if k not in pico_fields
        and not k.startswith('orig_') and not k.startswith('suggestion_')
        and k not in ['return_to', 'narrow_note', 'narrow_question'] %}
    <input type="hidden" name="{{ k }}" value="{{ v }}">
    {% endfor %}
    {% for f in pico_fields %}
    <input type="hidden" name="orig_{{ f }}" value="{{ answers.get('orig_' + f, '') }}">
    {% endfor %}
    {% if narrow %}
    <input type="hidden" name="narrow_note" value="{{ narrow.note or '' }}">
    {% for q in narrow.clarifying_questions %}
    <input type="hidden" name="narrow_question" value="{{ q }}">
    {% endfor %}
    {% endif %}
```

Replace the per-field block:

```html
    {% for f in pico_fields %}
    <div class="row" style="flex-direction:column;align-items:stretch;padding:12px 0">
      <h3>{{ loop.index }}. {{ field_meta[f].label }}</h3>
      <p class="muted small">{{ field_meta[f].hint }}</p>
      {% if answers.get(f) and answers.get(f) == answers.get('orig_' + f) %}
      <span class="badge b-done" style="align-self:flex-start">AI suggested</span>
      {% endif %}
      <textarea name="{{ f }}">{{ answers.get(f, "") }}</textarea>
    </div>
    {% endfor %}
```

with:

```html
    {% for f in pico_fields %}
    <div class="row" style="flex-direction:column;align-items:stretch;padding:12px 0">
      <h3>{{ loop.index }}. {{ field_meta[f].label }}</h3>
      <p class="muted small">{{ field_meta[f].hint }}</p>
      {% if answers.get(f) and answers.get(f) == answers.get('orig_' + f) %}
      <span class="badge b-done" style="align-self:flex-start">AI suggested</span>
      {% endif %}
      {% if narrow and narrow.suggestions.get(f) and narrow.suggestions.get(f) != answers.get(f) %}
      <div class="notice" style="text-align:left;padding:10px">
        <p class="small">Suggested: {{ narrow.suggestions[f] }}</p>
        <input type="hidden" name="suggestion_{{ f }}" value="{{ narrow.suggestions[f] }}">
        <button type="submit" name="field" value="{{ f }}" class="secondary"
                formaction="/store/{{ slug }}/protocol/pico/apply">Use this wording</button>
      </div>
      {% endif %}
      <textarea name="{{ f }}">{{ answers.get(f, "") }}</textarea>
    </div>
    {% endfor %}
```

Replace the actions block:

```html
    <div class="actions">
      <button type="submit">Next: Search query</button>
    </div>
```

with:

```html
    <div class="actions">
      <button type="submit" class="secondary" formaction="/store/{{ slug }}/protocol/narrow">Narrow with AI</button>
      {% if answers.get('return_to') == 'confirm' %}
      <button type="submit" formaction="/store/{{ slug }}/protocol/pico/refine-done">Save &amp; update query/criteria</button>
      {% else %}
      <button type="submit">Next: Search query</button>
      {% endif %}
    </div>
```

(`pico/refine-done` doesn't exist yet — it's added in Task 4. Until then this branch is unreachable because nothing sets `return_to=confirm` yet.)

- [ ] **Step 6: Run the tests to verify they pass**

Run: `pytest tests/webapp/test_protocol_wizard.py -v`
Expected: PASS (7 tests)

- [ ] **Step 7: Commit**

```bash
git add src/living_evidence/webapp/routes/protocol.py \
        src/living_evidence/webapp/templates/protocol/pico.html \
        tests/webapp/test_protocol_wizard.py
git commit -m "webapp: add whole-PICO-block Narrow with AI + per-field apply"
```

---

## Task 4: End-of-protocol "Refine PICO with AI" (confirm step)

**Files:**
- Modify: `src/living_evidence/webapp/routes/protocol.py`
- Modify: `src/living_evidence/webapp/templates/protocol/confirm.html`
- Modify: `tests/webapp/test_protocol_wizard.py`

- [ ] **Step 1: Write the failing tests**

Append to `tests/webapp/test_protocol_wizard.py`:

```python
def test_refine_pico_at_confirm_regenerates_query_and_criteria(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    config_path.write_text(json.dumps({"openrouter_api_key": "k"}), encoding="utf-8")

    class FakeDrafter:
        def __init__(self, api_key, model, post=None):
            pass

        def draft_query(self, research_question, picos):
            return "REGENERATED QUERY"

        def draft_criteria(self, research_question, picos):
            return {"inclusion": ["regenerated rule"], "exclusion": ["regenerated exclusion"],
                    "scope_string": "regenerated scope"}

    import living_evidence.webapp.routes.protocol as protocol_mod
    monkeypatch.setattr(protocol_mod, "OpenRouterProtocolDrafter", FakeDrafter)

    r = client.post("/store/demo/protocol/pico/refine-done", data={
        "research_question": ANSWERS["research_question"],
        **{f: ANSWERS[f] for f in PICO_FIELDS},
        "query_text": "old query", "inclusion": "old inclusion",
        "exclusion": "old exclusion", "scope_string": "old scope",
        "return_to": "confirm",
    })
    assert r.status_code == 200
    assert "REGENERATED QUERY" in r.text
    assert "regenerated rule" in r.text
    assert "regenerated scope" in r.text
    assert "old query" not in r.text


def test_confirm_page_has_refine_pico_button(app_client):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    pico_answers = _pico_answers()
    r = client.post("/store/demo/protocol", data=pico_answers)
    accumulated = {k: v for k, v in pico_answers.items() if k != "step"}
    accumulated["query_text"] = _extract_textarea(r.text, "query_text")
    r = client.post("/store/demo/protocol", data={"step": "query", **accumulated})
    accumulated["inclusion"] = _extract_textarea(r.text, "inclusion")
    accumulated["exclusion"] = _extract_textarea(r.text, "exclusion")
    accumulated["scope_string"] = "scope"
    r = client.post("/store/demo/protocol", data={"step": "criteria", **accumulated})
    assert "Refine PICO with AI" in r.text
```

- [ ] **Step 2: Run to verify failure**

Run: `pytest tests/webapp/test_protocol_wizard.py::test_refine_pico_at_confirm_regenerates_query_and_criteria -v`
Expected: FAIL — `404 Not Found` (`/protocol/pico/refine-done` doesn't exist yet).

- [ ] **Step 3: Add the `pico/refine-done` route**

Add after `protocol_pico_apply`:

```python
@router.post("/store/{slug}/protocol/pico/refine-done")
async def protocol_pico_refine_done(request: Request, slug: str):
    _store_dir(request, slug)
    form = await request.form()
    answers = _drop_pico_scratch({k: v for k, v in form.items()})
    research_question = answers.get("research_question", "")
    picos = {f: answers.get(f) for f in PICO_FIELDS}
    answers["query_text"] = _draft_query(request, research_question, picos)
    criteria = _draft_criteria(request, research_question, picos)
    answers["inclusion"] = "\n".join(criteria["inclusion"])
    answers["exclusion"] = "\n".join(criteria["exclusion"])
    answers["scope_string"] = criteria["scope_string"]
    return _render_step(request, slug, "confirm", answers)
```

- [ ] **Step 4: Add the "Refine PICO with AI" button to `confirm.html`**

In `src/living_evidence/webapp/templates/protocol/confirm.html`, replace:

```html
  <form method="post" action="/store/{{ slug }}/protocol/confirm">
    {% for k, v in answers.items() %}
    <input type="hidden" name="{{ k }}" value="{{ v }}">
    {% endfor %}
    <div class="actions"><button type="submit">Confirm &amp; save protocol</button></div>
  </form>
```

with:

```html
  <form method="post" action="/store/{{ slug }}/protocol/narrow">
    <input type="hidden" name="return_to" value="confirm">
    {% for k, v in answers.items() %}
    <input type="hidden" name="{{ k }}" value="{{ v }}">
    {% endfor %}
    <div class="actions"><button type="submit" class="secondary">Refine PICO with AI</button></div>
  </form>
  <form method="post" action="/store/{{ slug }}/protocol/confirm">
    {% for k, v in answers.items() %}
    <input type="hidden" name="{{ k }}" value="{{ v }}">
    {% endfor %}
    <div class="actions"><button type="submit">Confirm &amp; save protocol</button></div>
  </form>
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `pytest tests/webapp/test_protocol_wizard.py -v`
Expected: PASS (9 tests)

- [ ] **Step 6: Commit**

```bash
git add src/living_evidence/webapp/routes/protocol.py \
        src/living_evidence/webapp/templates/protocol/confirm.html \
        tests/webapp/test_protocol_wizard.py
git commit -m "webapp: add end-of-protocol Refine PICO with AI, regenerating query/criteria"
```

---

## Task 5: Fail-open safety net tests

**Files:**
- Modify: `tests/webapp/test_protocol_wizard.py`

No production code changes — `refine_picos` is already fail-open (see `src/living_evidence/tools/intent/refine.py`); this task locks that guarantee in at the webapp boundary across the entry points added in Tasks 2–4.

- [ ] **Step 1: Write the tests**

Append to `tests/webapp/test_protocol_wizard.py`:

```python
def test_pico_step_renders_without_api_key_configured(app_client):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    r = client.post("/store/demo/protocol",
                    data={"step": "research_question", "research_question": ANSWERS["research_question"]})
    assert r.status_code == 200
    assert "AI suggested" not in r.text
    assert "LLM refiner off" in r.text


def test_pico_step_fails_open_when_refiner_unreachable(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    config_path.write_text(json.dumps({"openrouter_api_key": "k"}), encoding="utf-8")

    from living_evidence.tools.intent.refine import RefineUnreachable

    class FailingRefiner:
        def __init__(self, api_key, model, post=None):
            pass

        def refine_picos(self, picos, research_question):
            raise RefineUnreachable("network error: boom")

    import living_evidence.webapp.routes.protocol as protocol_mod
    monkeypatch.setattr(protocol_mod, "OpenRouterIntentRefiner", FailingRefiner)

    r = client.post("/store/demo/protocol",
                    data={"step": "research_question", "research_question": ANSWERS["research_question"]})
    assert r.status_code == 200
    assert "unreachable" in r.text
```

- [ ] **Step 2: Run the full test file**

Run: `pytest tests/webapp/test_protocol_wizard.py -v`
Expected: PASS (11 tests) — no production code was touched, so these should pass immediately given Tasks 1–4 are complete; if either fails, it means the fail-open contract from `refine_picos` isn't reaching the template (check `_render_step`'s `narrow_result` plumbing from Task 2/Step 5).

- [ ] **Step 3: Run the full test suite**

Run: `pytest`
Expected: PASS (all ~570+ tests, no regressions elsewhere)

- [ ] **Step 4: Commit**

```bash
git add tests/webapp/test_protocol_wizard.py
git commit -m "webapp: test fail-open behavior for LLM-assisted PICO across all entry points"
```
