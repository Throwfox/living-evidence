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
from living_evidence.tools.schema.steps import project_query, refine_model
from living_evidence.tools.state.io import load_state, save_state, state_path
from living_evidence.tools.state.ledger import Picos, Protocol, set_protocol
from living_evidence.tools.config import strip_placeholders
from living_evidence.webapp.view_mode import keep_view, view_of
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

_PICO_SCRATCH_PREFIXES = ("orig_", "suggestion_")
_PICO_SCRATCH_KEYS = ("narrow_note", "narrow_question", "field", "return_to", "step")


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
        return strip_placeholders(json.loads(cfg_path.read_text(encoding="utf-8")))
    return {}


def _scope_baseline(answers: dict) -> str:
    return json.dumps({key: answers.get(key) or "" for key in
                       ["research_question", *PICO_FIELDS]}, sort_keys=True)


def _render_step(request: Request, slug: str, step: str, answers: dict,
                  error: str | None = None, narrow_result: dict | None = None):
    answers = dict(answers)
    if step in ("query", "criteria", "confirm") and "_scope_baseline" not in answers:
        answers["_scope_baseline"] = _scope_baseline(answers)
    state = load_state(_store_dir(request, slug))
    ctx = {"slug": slug, "active": "protocol", "step": step, "steps": STEPS,
           "project_name": state.project_name,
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
    return OpenRouterIntentRefiner(api_key, refine_model(cfg)), cfg


def _refine(request: Request, picos: dict, research_question: str) -> dict:
    agent, _ = _refiner(request)
    return refine_picos(picos, research_question, agent=agent)


def _narrow_from_form(form) -> dict | None:
    """Reconstruct a narrow-result dict from the hidden fields pico.html
    carries between submits, without re-calling the LLM."""
    questions = form.getlist("narrow_question")
    suggestions = {f: form.get(f"suggestion_{f}") for f in PICO_FIELDS if form.get(f"suggestion_{f}")}
    note = form.get("narrow_note") or None
    if not questions and not suggestions and not note:
        return None
    return {"clarifying_questions": list(questions), "suggestions": suggestions, "note": note}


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
def protocol_start(request: Request, slug: str, edit: bool = False):
    store = _store_dir(request, slug)
    state = load_state(store)
    if state.protocol:
        p = state.protocol
        if not edit:
            saved_events = [event for event in state.lineage if event.kind == "intent-bump"]
            from living_evidence.tools.step_summary import step_summary
            said = step_summary(store, "protocol") if view_of(request) == "simple" else None
            return keep_view(request, request.app.state.templates.TemplateResponse(
                request, "protocol/review.html", {
                    "said": said,
                    "slug": slug,
                    "active": "protocol",
                    "project_name": state.project_name,
                    "protocol": p,
                    "picos": p.picos.model_dump(),
                    "history": [{
                        "version": version.version,
                        "research_question": version.research_question,
                        "picos": version.picos.model_dump(),
                        "inclusion": version.inclusion,
                        "exclusion": version.exclusion,
                        "scope_string": version.scope_string,
                    } for version in p.history],
                    "query_text": project_query(store, state),
                    "saved_at": saved_events[-1].date if saved_events else None,
                    "pico_fields": PICO_FIELDS,
                    "field_meta": FIELD_META,
                }))
        answers = {"research_question": p.research_question, **p.picos.model_dump(),
                   "inclusion": "\n".join(p.inclusion), "exclusion": "\n".join(p.exclusion),
                   "scope_string": p.scope_string, "query_text": project_query(store, state) or ""}
    else:
        answers = {}
    if state.protocol:
        answers["_scope_baseline"] = _scope_baseline(answers)
    return _render_step(request, slug, "research_question", answers)


@router.post("/store/{slug}/protocol")
async def protocol_step(request: Request, slug: str):
    _store_dir(request, slug)  # 404s if the store doesn't exist
    form = await request.form()
    current = form.get("step", "research_question")
    if current not in STEPS:
        raise HTTPException(400, f"unknown protocol step {current!r}")
    answers = {k: v for k, v in form.items() if k not in ("step", "navigate_to")}
    if current == "pico":
        answers = _drop_pico_scratch(answers)
    navigate_to = form.get("navigate_to")
    if navigate_to is not None:
        if navigate_to not in STEPS or STEPS.index(navigate_to) >= STEPS.index(current):
            raise HTTPException(400, f"cannot navigate from {current!r} to {navigate_to!r}")
        return _render_step(request, slug, navigate_to, answers)
    if current == "confirm":
        raise HTTPException(400, "Use the confirm-and-save action to save the protocol")
    if current == "pico" and answers.get("_scope_baseline") and (
            answers["_scope_baseline"] != _scope_baseline(answers)):
        state = load_state(_store_dir(request, slug))
        return request.app.state.templates.TemplateResponse(request, "protocol/scope_changed.html", {
            "slug": slug, "project_name": state.project_name, "active": "protocol",
            "answers": answers,
        })
    next_step = STEPS[STEPS.index(current) + 1]

    picos = {f: answers.get(f) for f in PICO_FIELDS}
    research_question = answers.get("research_question", "")
    if next_step == "pico" and research_question and not any(picos.values()):
        narrow_result = _refine(request, picos, research_question)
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


@router.post("/store/{slug}/protocol/update-dependent")
async def protocol_update_dependent(request: Request, slug: str):
    _store_dir(request, slug)
    form = await request.form()
    choice = form.get("choice")
    if choice not in {"regenerate", "manual"}:
        raise HTTPException(400, "Choose whether to regenerate or edit manually")
    answers = {k: v for k, v in form.items() if k not in ("choice", "step", "return_to")}
    if choice == "regenerate":
        picos = {f: answers.get(f) for f in PICO_FIELDS}
        question = answers.get("research_question", "")
        answers["query_text"] = _draft_query(request, question, picos)
        criteria = _draft_criteria(request, question, picos)
        answers.update(inclusion="\n".join(criteria["inclusion"]),
                       exclusion="\n".join(criteria["exclusion"]),
                       scope_string=criteria["scope_string"])
    answers["_scope_baseline"] = _scope_baseline(answers)
    return _render_step(request, slug, "query", answers)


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
    if not suggestion:
        raise HTTPException(400, f"no suggestion submitted for field {field!r}")
    answers = {k: v for k, v in form.items() if k != "field"}
    answers[field] = suggestion
    answers[f"orig_{field}"] = suggestion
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
    answers["_scope_baseline"] = _scope_baseline(answers)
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
    fields = ("research_question", "picos", "inclusion", "exclusion", "scope_string")
    query_text = answers.get("query_text", "").strip() or None
    changed = state.protocol and (any(getattr(state.protocol, key) != getattr(protocol, key)
                                     for key in fields) or project_query(store, state) != query_text)
    if state.protocol and not changed:
        return RedirectResponse(f"/store/{slug}", status_code=303)
    if changed:
        from living_evidence.tools.schema.cli import checkpoint_after
        checkpoint_after(state, store, "protocol", config={"reason": "before-protocol-change"},
                         counts={}, now=now)
    set_protocol(state, protocol, now=now)
    if changed:
        from living_evidence.tools.state.ledger import invalidate_protocol_results
        invalidate_protocol_results(state, now)
    state.query = query_text
    save_state(state, store)
    return RedirectResponse(f"/store/{slug}", status_code=303)
