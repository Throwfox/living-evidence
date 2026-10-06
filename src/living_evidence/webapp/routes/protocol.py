"""Protocol phase: embeds literature-search's fillable PICOS/criteria form
(via its branded iframe shell) and, on save, bridges the browser-exported
protocol.json into this store's ledger Protocol. literature-search owns the
interview/clarification UX and the per-source query-draft preview; this
route only generates the form, accepts what comes back, and persists it
through the same set_protocol() the rest of the pipeline already uses.
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from living_evidence.tools.intent.literature_search import (
    ledger_protocol_to_prefill_dict, resolve_literature_search_home, run_protocol_draft_criteria,
    run_protocol_draft_picos, run_protocol_draft_queries, run_protocol_narrow, run_protocol_save,
    run_protocol_ui,
)
from living_evidence.tools.state.io import load_state, save_state, state_path
from living_evidence.tools.state.ledger import Protocol, set_protocol

router = APIRouter()

_SHELL_BRAND = "Living Evidence"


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


def _literature_search_home(request: Request) -> Path:
    home = resolve_literature_search_home(_config(request), request.app.state.config_path, env=os.environ)
    if home is None:
        raise HTTPException(400, "literature_search_home not set in config.json (required for the Protocol phase)")
    return home


def _require_openrouter_api_key(cfg: dict) -> str:
    api_key = cfg.get("openrouter_api_key")
    if not api_key:
        raise HTTPException(400, "openrouter_api_key not set in config.json (required for AI-assist)")
    return api_key


def _regenerate_form(home: Path, slug: str, store: Path, prefill: dict | None,
                     narrow_result: dict | None, term_expansion: dict | None = None) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        prefill_path = None
        if prefill is not None:
            prefill_path = Path(tmp) / "prefill.json"
            prefill_path.write_text(json.dumps(prefill), encoding="utf-8")
        narrow_result_path = None
        if narrow_result is not None:
            narrow_result_path = Path(tmp) / "narrow-result.json"
            narrow_result_path.write_text(json.dumps(narrow_result), encoding="utf-8")
        term_expansion_path = None
        if term_expansion is not None:
            term_expansion_path = Path(tmp) / "term-expansion.json"
            term_expansion_path.write_text(json.dumps(term_expansion), encoding="utf-8")
        result = run_protocol_ui(home, slug=slug, output_dir=store, mode="structured-backend",
                                  prefill_path=prefill_path, narrow_result_path=narrow_result_path,
                                  term_expansion_path=term_expansion_path, shell_brand=_SHELL_BRAND)
    if result.returncode != 0:
        raise HTTPException(500, f"literature-search protocol-ui failed: {result.stderr}")


def _draft_model(cfg: dict) -> str:
    return cfg.get("protocol_draft", {}).get("model") or "anthropic/claude-sonnet-4.6"


async def _ai_draft_and_regenerate(request: Request, slug: str, run_launcher, merge) -> dict:
    """Shared shape for draft-picos/draft-criteria: call `run_launcher` with
    the posted protocol, merge the JSON result's fields into that draft via
    `merge(protocol, draft) -> prefill`, and regenerate the form with that
    prefill (no narrow_result/term_expansion carried over)."""
    store = _store_dir(request, slug)
    home = _literature_search_home(request)
    cfg = _config(request)
    api_key = _require_openrouter_api_key(cfg)
    model = _draft_model(cfg)

    body = await request.json()
    protocol = body.get("protocol") or {}

    with tempfile.TemporaryDirectory() as tmp:
        input_path = Path(tmp) / "protocol.json"
        input_path.write_text(json.dumps(protocol), encoding="utf-8")
        output_path = Path(tmp) / "result.json"
        result = run_launcher(home, input_path=input_path, output_path=output_path,
                              api_key=api_key, model=model)
        if result.returncode != 0:
            raise HTTPException(400, f"AI-assist failed: {result.stderr}")
        draft = json.loads(output_path.read_text(encoding="utf-8"))

    _regenerate_form(home, slug, store, merge(protocol, draft), None)
    return {"ok": True}


@router.get("/store/{slug}/protocol")
def protocol_page(request: Request, slug: str):
    store = _store_dir(request, slug)
    home = _literature_search_home(request)
    state = load_state(store)

    prefill = ledger_protocol_to_prefill_dict(state.protocol) if state.protocol else None
    _regenerate_form(home, slug, store, prefill, None)

    return request.app.state.templates.TemplateResponse(request, "protocol/embed.html", {
        "slug": slug, "active": "protocol",
    })


@router.post("/store/{slug}/protocol/save")
async def protocol_save(request: Request, slug: str):
    store = _store_dir(request, slug)
    home = _literature_search_home(request)
    form = await request.form()

    upload = form.get("protocol_file")
    if upload is None or not getattr(upload, "filename", ""):
        raise HTTPException(400, "protocol_file is required")
    raw = (await upload.read()).decode("utf-8", errors="replace")

    queries_raw = None
    queries_upload = form.get("queries_file")
    if queries_upload is not None and getattr(queries_upload, "filename", ""):
        queries_raw = (await queries_upload.read()).decode("utf-8", errors="replace")

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        input_path = tmp_dir / f"protocol-{slug}.json"
        input_path.write_text(raw, encoding="utf-8")
        result = run_protocol_save(home, input_path=input_path, slug=slug, output_dir=tmp_dir,
                                    mode="structured-backend")
        if result.returncode != 0:
            raise HTTPException(400, f"could not save that protocol: {result.stderr}")
        le_protocol = json.loads((tmp_dir / "le-protocol.json").read_text(encoding="utf-8"))

    protocol = Protocol.model_validate(le_protocol)
    now = datetime.now(timezone.utc).isoformat()
    state = load_state(store)
    set_protocol(state, protocol, now=now)

    if queries_raw:
        by_source = json.loads(queries_raw).get("queries_by_source", {})
        # Keep every source's query (as shown in the form: the hand edit if
        # any, else the generated one). PubMed's is `query`; the rest go to
        # source_queries - the Find page fills its boxes from these.
        for src, drafts in by_source.items():
            text = (drafts or [{}])[0].get("text") if isinstance(drafts, list) else None
            if not text:
                continue
            if src == "pubmed":
                state.query = text
            else:
                state.source_queries[src] = text

    save_state(state, store)
    return RedirectResponse(f"/store/{slug}", status_code=303)


@router.post("/store/{slug}/protocol/narrow")
async def protocol_narrow_endpoint(request: Request, slug: str):
    """Called by the embedded form's "Narrow with AI" buttons via
    postMessage -> fetch. Runs literature-search's protocol-narrow, then
    regenerates the form with the (unchanged) posted draft as prefill and
    the narrow result baked in as a suggestions panel."""
    store = _store_dir(request, slug)
    home = _literature_search_home(request)
    cfg = _config(request)
    api_key = _require_openrouter_api_key(cfg)
    model = cfg.get("models", {}).get("intent") or cfg.get("models", {}).get("classify") \
        or "anthropic/claude-sonnet-4.6"

    body = await request.json()
    protocol = body.get("protocol") or {}
    field = body.get("field")
    existing = body.get("existing")

    with tempfile.TemporaryDirectory() as tmp:
        input_path = Path(tmp) / "protocol.json"
        input_path.write_text(json.dumps(protocol), encoding="utf-8")
        existing_path = None
        if existing is not None:
            existing_path = Path(tmp) / "existing.json"
            existing_path.write_text(json.dumps(existing), encoding="utf-8")
        output_path = Path(tmp) / "narrow-result.json"
        result = run_protocol_narrow(home, input_path=input_path, output_path=output_path,
                                     api_key=api_key, model=model, field=field, existing_path=existing_path)
        if result.returncode != 0:
            raise HTTPException(400, f"could not narrow that protocol: {result.stderr}")
        narrow_result = json.loads(output_path.read_text(encoding="utf-8"))

    _regenerate_form(home, slug, store, protocol, narrow_result)
    return {"ok": True}


@router.post("/store/{slug}/protocol/draft-picos")
async def protocol_draft_picos_endpoint(request: Request, slug: str):
    """Called by the embedded form's "Generate PICO, Design, period & type"
    button. Runs literature-search's protocol-draft-picos (reads just the
    posted research_objective), overwrites all 7 PICO/design/period/type
    fields in the posted draft, and regenerates the form with that as
    prefill -- inclusion/exclusion/scope_string are left untouched."""
    return await _ai_draft_and_regenerate(
        request, slug, run_protocol_draft_picos,
        lambda protocol, draft: {
            **protocol,
            **{f: draft[f] for f in ("population", "intervention", "comparator", "outcome",
                                     "study_design", "data_source_type", "study_year_period",
                                     "study_type")},
        })


@router.post("/store/{slug}/protocol/draft-criteria")
async def protocol_draft_criteria_endpoint(request: Request, slug: str):
    """Called by the embedded form's "Generate Inclusion & Exclusion Criteria
    with AI" button. Runs literature-search's protocol-draft, folds the
    result's inclusion/exclusion/scope_string into the posted draft, and
    regenerates the form with that as prefill."""
    return await _ai_draft_and_regenerate(
        request, slug, run_protocol_draft_criteria,
        lambda protocol, draft: {**protocol, "criteria": draft["criteria"],
                                 "inclusion": draft["inclusion"], "exclusion": draft["exclusion"],
                                 "scope_string": draft["scope_string"]})


@router.post("/store/{slug}/protocol/draft-queries")
async def protocol_draft_queries_endpoint(request: Request, slug: str):
    """Called by the embedded form's "Generate Query Drafts with AI" button.
    Runs literature-search's protocol-draft-queries (expanding P/I/O/
    study_type using inclusion/exclusion) and bakes the result in as
    term_expansion -- the posted draft's fields are otherwise unchanged;
    the query-draft builder is what actually uses the expanded terms."""
    store = _store_dir(request, slug)
    home = _literature_search_home(request)
    cfg = _config(request)
    api_key = _require_openrouter_api_key(cfg)
    model = _draft_model(cfg)

    body = await request.json()
    protocol = body.get("protocol") or {}

    with tempfile.TemporaryDirectory() as tmp:
        input_path = Path(tmp) / "protocol.json"
        input_path.write_text(json.dumps(protocol), encoding="utf-8")
        output_path = Path(tmp) / "term-expansion.json"
        result = run_protocol_draft_queries(home, input_path=input_path, output_path=output_path,
                                            api_key=api_key, model=model)
        if result.returncode != 0:
            raise HTTPException(400, f"AI-assist failed: {result.stderr}")
        term_expansion = json.loads(output_path.read_text(encoding="utf-8"))

    _regenerate_form(home, slug, store, protocol, None, term_expansion)
    return {"ok": True}
