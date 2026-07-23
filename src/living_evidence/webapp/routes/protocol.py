"""Guided protocol-setup wizard: research question -> PICO -> generated
search query (editable) -> AI-drafted inclusion/exclusion/scope (editable) ->
confirm. Answers are carried between steps as hidden form fields (no
server-side session) -- one step per page, mirroring the skill's "one
question per turn" interview style it replaces.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import ValidationError

from living_evidence.agent.openrouter_intent import OpenRouterIntentRefiner
from living_evidence.tools.intent.refine import refine_picos
from living_evidence.tools.state.io import load_state, save_state, state_path
from living_evidence.tools.state.ledger import Picos, Protocol, set_protocol
from living_evidence.webapp.drafting import (
    DraftingUnreachable, OpenRouterProtocolDrafter, fallback_criteria, fallback_query,
)

router = APIRouter()

PICO_FIELDS = ["population", "intervention", "comparator", "outcome", "study_design"]
STEPS = ["research_question", "pico", "query", "criteria", "confirm"]

FIELD_META = {
    "population": {"label": "Population",
                   "hint": 'Who/what is being studied? e.g. "adults with type 2 diabetes '
                           'or obesity eligible for GLP-1 RA therapy"'},
    "intervention": {"label": "Intervention",
                      "hint": 'The treatment/exposure of interest, e.g. "GLP-1 receptor '
                              'agonist use (any agent)"'},
    "comparator": {"label": "Comparator",
                   "hint": 'What is it compared against? e.g. "non-use, or other '
                           'glucose-lowering drugs" -- or "any/none"'},
    "outcome": {"label": "Outcome", "hint": 'What outcome do you care about? e.g. "any cancer outcome"'},
    "study_design": {"label": "Study design",
                     "hint": 'What kinds of studies count? e.g. "non-interventional '
                             'real-world evidence studies"'},
}

_PICO_SCRATCH_PREFIXES = ("orig_", "option_")
_PICO_SCRATCH_KEYS = ("narrow_note", "open_question", "apply", "return_to", "step")


def _drop_pico_scratch(answers: dict) -> dict:
    """Strip the pico page's own bookkeeping fields before they leak into
    later wizard steps (query/criteria/confirm carry every unrecognized
    answer forward as a hidden field)."""
    return {k: v for k, v in answers.items()
            if not k.startswith(_PICO_SCRATCH_PREFIXES) and k not in _PICO_SCRATCH_KEYS}


def _store_dir(request: Request, slug: str) -> Path:
    store = request.app.state.stores_root / slug
    if not state_path(store).exists():
        raise HTTPException(404, f"no store named {slug!r}")
    return store


def _config(request: Request) -> dict:
    cfg_path = request.app.state.config_path
    if cfg_path.exists():
        return json.loads(cfg_path.read_text(encoding="utf-8"))
    return {}


def _render_step(request: Request, slug: str, step: str, answers: dict,
                  error: str | None = None, narrow_result: dict | None = None):
    ctx = {"slug": slug, "active": "protocol", "step": step, "steps": STEPS,
           "step_no": STEPS.index(step) + 1, "total_steps": len(STEPS), "answers": answers,
           "pico_fields": PICO_FIELDS, "field_meta": FIELD_META,
           "narrow": narrow_result, "import_error": error}
    return request.app.state.templates.TemplateResponse(request, f"protocol/{step}.html", ctx)


def _drafter(request: Request) -> tuple[OpenRouterProtocolDrafter | None, dict]:
    cfg = _config(request)
    api_key = cfg.get("openrouter_api_key")
    if not api_key:
        return None, cfg
    pd_cfg = cfg.get("protocol_draft", {})
    return OpenRouterProtocolDrafter(api_key, pd_cfg.get("model", "anthropic/claude-sonnet-4.6")), cfg


def _refiner(request: Request) -> tuple[OpenRouterIntentRefiner | None, dict]:
    cfg = _config(request)
    api_key = cfg.get("openrouter_api_key")
    if not api_key:
        return None, cfg
    models_cfg = cfg.get("models", {})
    model = models_cfg.get("intent") or models_cfg.get("classify") or "anthropic/claude-sonnet-4.6"
    return OpenRouterIntentRefiner(api_key, model), cfg


def _refine(request: Request, picos: dict, research_question: str,
            field: str | None = None) -> dict:
    agent, _ = _refiner(request)
    return refine_picos(picos, research_question, agent=agent, field=field)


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


def _draft_query(request: Request, research_question: str, picos: dict) -> str:
    drafter, _ = _drafter(request)
    if drafter is None:
        return fallback_query(research_question, picos)
    try:
        return drafter.draft_query(research_question, picos)
    except DraftingUnreachable:
        return fallback_query(research_question, picos)


def _draft_criteria(request: Request, research_question: str, picos: dict) -> dict:
    drafter, _ = _drafter(request)
    if drafter is None:
        return fallback_criteria(research_question, picos)
    try:
        return drafter.draft_criteria(research_question, picos)
    except DraftingUnreachable:
        return fallback_criteria(research_question, picos)


@router.get("/store/{slug}/protocol")
def protocol_start(request: Request, slug: str):
    store = _store_dir(request, slug)
    state = load_state(store)
    answers = {}
    if state.protocol:
        p = state.protocol
        answers = {"research_question": p.research_question, **p.picos.model_dump(),
                   "inclusion": "\n".join(p.inclusion), "exclusion": "\n".join(p.exclusion),
                   "scope_string": p.scope_string, "query_text": state.query or ""}
    return _render_step(request, slug, "research_question", answers)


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
        # No silent auto-apply -- render the same options panel Narrow with AI
        # uses, and let the user pick, exactly like an explicit narrow would.
        narrow_result = _refine(request, picos, research_question)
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


@router.post("/store/{slug}/protocol/pico/refine-done")
async def protocol_pico_refine_done(request: Request, slug: str):
    # Unlike protocol_step's query/criteria drafting, this always regenerates --
    # the user just changed PICO from the confirm page, so the previously-drafted
    # query/criteria are stale and must be resynced, not preserved.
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


@router.post("/store/{slug}/protocol/import")
async def protocol_import(request: Request, slug: str):
    """Skip the guided walk: paste or upload a full protocol.json (the same
    shape `LE intent --from` takes) and jump straight to the query step with
    everything else already filled in, ready to review."""
    _store_dir(request, slug)  # 404s if the store doesn't exist
    form = await request.form()
    upload = form.get("file")
    raw = None
    if upload is not None and getattr(upload, "filename", ""):
        raw = (await upload.read()).decode("utf-8", errors="replace")
    else:
        raw = (form.get("json_text") or "").strip() or None

    if not raw:
        return _render_step(request, slug, "research_question", {},
                            error="Paste protocol JSON or choose a file to import.")
    try:
        protocol = Protocol.model_validate(json.loads(raw))
    except (json.JSONDecodeError, ValidationError) as exc:
        return _render_step(request, slug, "research_question", {},
                            error=f"Could not parse that as a protocol.json: {exc}")

    picos = {f: (getattr(protocol.picos, f) or "") for f in PICO_FIELDS}
    answers = {"research_question": protocol.research_question, **picos,
              "inclusion": "\n".join(protocol.inclusion),
              "exclusion": "\n".join(protocol.exclusion),
              "scope_string": protocol.scope_string,
              "query_text": _draft_query(request, protocol.research_question, picos)}
    return _render_step(request, slug, "query", answers)


@router.post("/store/{slug}/protocol/confirm")
async def protocol_confirm(request: Request, slug: str):
    store = _store_dir(request, slug)
    form = await request.form()
    answers = dict(form)
    protocol = Protocol(
        research_question=answers.get("research_question", ""),
        picos=Picos(**{f: (answers.get(f) or None) for f in PICO_FIELDS}),
        inclusion=[ln.strip() for ln in answers.get("inclusion", "").splitlines() if ln.strip()],
        exclusion=[ln.strip() for ln in answers.get("exclusion", "").splitlines() if ln.strip()],
        scope_string=answers.get("scope_string", ""),
    )
    now = datetime.now(timezone.utc).isoformat()
    state = load_state(store)
    set_protocol(state, protocol, now=now)
    query_text = answers.get("query_text")
    if query_text:
        state.query = query_text
    save_state(state, store)
    return RedirectResponse(f"/store/{slug}", status_code=303)
