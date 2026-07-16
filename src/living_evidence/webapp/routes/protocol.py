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

from living_evidence.tools.state.io import load_state, save_state, state_path
from living_evidence.tools.state.ledger import Picos, Protocol, set_protocol
from living_evidence.webapp.drafting import (
    DraftingUnreachable, OpenRouterProtocolDrafter, fallback_criteria, fallback_query,
)

router = APIRouter()

PICO_FIELDS = ["population", "intervention", "comparator", "outcome", "study_design"]
STEPS = ["research_question", *PICO_FIELDS, "query", "criteria", "confirm"]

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


def _render_step(request: Request, slug: str, step: str, answers: dict):
    template = "protocol/pico_field.html" if step in FIELD_META else f"protocol/{step}.html"
    ctx = {"slug": slug, "active": "protocol", "step": step, "steps": STEPS,
           "step_no": STEPS.index(step) + 1, "total_steps": len(STEPS), "answers": answers,
           "field": FIELD_META.get(step)}
    return request.app.state.templates.TemplateResponse(request, template, ctx)


def _drafter(request: Request) -> tuple[OpenRouterProtocolDrafter | None, dict]:
    cfg = _config(request)
    api_key = cfg.get("openrouter_api_key")
    if not api_key:
        return None, cfg
    pd_cfg = cfg.get("protocol_draft", {})
    return OpenRouterProtocolDrafter(api_key, pd_cfg.get("model", "anthropic/claude-sonnet-4.6")), cfg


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
    next_step = STEPS[STEPS.index(current) + 1]

    picos = {f: answers.get(f) for f in PICO_FIELDS}
    research_question = answers.get("research_question", "")
    if next_step == "query":
        answers["query_text"] = _draft_query(request, research_question, picos)
    elif next_step == "criteria":
        criteria = _draft_criteria(request, research_question, picos)
        answers["inclusion"] = "\n".join(criteria["inclusion"])
        answers["exclusion"] = "\n".join(criteria["exclusion"])
        answers["scope_string"] = criteria["scope_string"]

    return _render_step(request, slug, next_step, answers)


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
