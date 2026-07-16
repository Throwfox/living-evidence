"""Thin wrapper pages over the remaining pipeline stages: find, extract
(+ the manual-PDF-drop workflow), review, normalize, canonicalize, mismatch,
fidelity, dashboard. Each stage calls the same runner function + builds the
same LLM client objects `schema/cli.py` does from config.json, and records
a checkpoint afterward via the same `checkpoint_after` helper the CLI uses.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse

from living_evidence.tools.schema.cli import _build_normalizer, checkpoint_after
from living_evidence.tools.state.io import load_state, save_state, state_path

router = APIRouter()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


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


def _render(request: Request, slug: str, active: str, template: str, ctx: dict):
    base_ctx = {"slug": slug, "active": active}
    base_ctx.update(ctx)
    return request.app.state.templates.TemplateResponse(request, template, base_ctx)


# ---- find -----------------------------------------------------------------

@router.get("/store/{slug}/find")
def find_page(request: Request, slug: str):
    store = _store_dir(request, slug)
    state = load_state(store)
    default_query = state.query or (state.protocol.scope_string if state.protocol else "")
    return _render(request, slug, "find", "stages/find.html",
                   {"phase": state.phases.get("find"), "default_query": default_query, "result": None})


@router.post("/store/{slug}/find")
def find_run(request: Request, slug: str, query: str = Form(...), retmax: int = Form(25),
             focus: str = Form("")):
    store = _store_dir(request, slug)
    from living_evidence.tools.sources import pubmed, clinicaltrials
    from living_evidence.tools.digest.gate import SubprocessGate
    from living_evidence.tools.pipeline import find_digest as _find_digest
    from living_evidence.tools.find.relevance import ScreeningProtocol
    from living_evidence.tools.sources.design import resolve_excluded_tiers, resolve_focus_name
    from living_evidence.tools.state.ledger import record_run

    cfg = _config(request)
    gate_cmd = cfg.get("citation_verify_cmd")
    if not gate_cmd:
        raise HTTPException(400, "citation_verify_cmd not set in config.json (gate is mandatory)")

    state = load_state(store)
    scope = None
    if state.protocol is not None:
        p = state.protocol
        scope = ScreeningProtocol(
            research_question=p.research_question, population=p.picos.population,
            intervention=p.picos.intervention, comparator=p.picos.comparator,
            outcome=p.picos.outcome, study_design=p.picos.study_design,
            inclusion=list(p.inclusion), exclusion=list(p.exclusion), scope_string=p.scope_string)

    ds = cfg.get("design_screen", {})
    explicit = set(ds["excluded_tiers"]) if "excluded_tiers" in ds else None
    focus = focus or ds.get("focus")
    excluded_tiers = resolve_excluded_tiers(focus, explicit)
    fetch_trials = resolve_focus_name(focus, explicit) != "rwd"

    api_key = cfg.get("ncbi_api_key")
    records = pubmed.search_pubmed(query, retmax=retmax, api_key=api_key)
    trials = (clinicaltrials.search_clinicaltrials(query, page_size=retmax) if fetch_trials else [])
    gate = SubprocessGate(gate_cmd if isinstance(gate_cmd, list) else [gate_cmd])

    judge = None
    or_key = cfg.get("openrouter_api_key")
    if or_key:
        from living_evidence.agent.dual_reviewer_judge import DualReviewerRelevanceJudge
        rj = cfg.get("relevance_judge", {})
        judge = DualReviewerRelevanceJudge(
            api_key=or_key, reviewer_a_model=rj.get("reviewer_a_model", "anthropic/claude-haiku-4.5"),
            reviewer_b_model=rj.get("reviewer_b_model", "google/gemini-3-flash-preview"),
            tiebreaker_model=rj.get("tiebreaker_model", "anthropic/claude-sonnet-4.6"),
            tiebreaker_enabled=rj.get("tiebreaker_enabled", True))

    rf = cfg.get("review_flag", {})
    result = _find_digest.run_find_digest(records, trials, gate=gate, store_dir=str(store), judge=judge,
                                          query=query, scope=scope, excluded_tiers=excluded_tiers,
                                          review_min_confidence=rf.get("min_confidence",
                                                                       _find_digest.DEFAULT_REVIEW_MIN_CONFIDENCE))
    record_run(state, result, now=_now())
    save_state(state, store)
    checkpoint_after(state, store, "find",
                     config={"retmax": retmax, "focus": focus,
                             "relevance_judge": cfg.get("relevance_judge") if or_key else None},
                     counts=result, now=_now())
    return _render(request, slug, "find", "stages/find.html",
                   {"phase": state.phases.get("find"), "default_query": query, "result": result})


# ---- extract (+ manual PDF drop-in workflow) -------------------------------

@router.get("/store/{slug}/extract")
def extract_page(request: Request, slug: str):
    store = _store_dir(request, slug)
    state = load_state(store)
    return _render(request, slug, "extract", "stages/extract.html",
                   {"phase": state.phases.get("extract"), "result": None})


def _run_extract(request: Request, store: Path):
    from living_evidence.tools.pipeline.extract_run import run_extract
    from living_evidence.tools.sources import pubmed
    from living_evidence.tools.state.ledger import record_extract

    cfg = _config(request)
    or_key = cfg.get("openrouter_api_key")
    if not or_key:
        raise HTTPException(400, "openrouter_api_key not set; extraction needs an LLM backend")
    api_key = cfg.get("ncbi_api_key")

    state = load_state(store)
    scope = state.protocol.scope_string if state.protocol else None

    from living_evidence.agent.dual_extractor import DualExtractorReconciler
    ex = cfg.get("extract", {})
    extractor = DualExtractorReconciler(
        api_key=or_key, a_model=ex.get("extractor_a_model", "anthropic/claude-haiku-4.5"),
        b_model=ex.get("extractor_b_model", "google/gemini-3-flash-preview"),
        judge_model=ex.get("judge_model", "anthropic/claude-sonnet-4.6"))

    from living_evidence.agent.dual_verifier import DualVerifier
    vf = cfg.get("verify", {})
    verifier = None if vf.get("enabled") is False else DualVerifier(
        api_key=or_key,
        verifier_a_model=vf.get("verifier_a_model", ex.get("extractor_a_model", "anthropic/claude-haiku-4.5")),
        verifier_b_model=vf.get("verifier_b_model", ex.get("extractor_b_model", "google/gemini-3-flash-preview")),
        judge_model=vf.get("judge_model", ex.get("judge_model", "anthropic/claude-sonnet-4.6")))

    result = run_extract(str(store), extractor, scope=scope, fetch=pubmed._default_fetch,
                         api_key=api_key, verifier=verifier)
    record_extract(state, result, now=_now())
    save_state(state, store)
    checkpoint_after(state, store, "extract",
                     config={"extractor_a_model": ex.get("extractor_a_model", "anthropic/claude-haiku-4.5"),
                             "extractor_b_model": ex.get("extractor_b_model", "google/gemini-3-flash-preview"),
                             "judge_model": ex.get("judge_model", "anthropic/claude-sonnet-4.6"),
                             "verify_enabled": vf.get("enabled") is not False},
                     counts=result, now=_now())
    return state, result


@router.post("/store/{slug}/extract")
def extract_run(request: Request, slug: str):
    store = _store_dir(request, slug)
    state, result = _run_extract(request, store)
    return _render(request, slug, "extract", "stages/extract.html",
                   {"phase": state.phases.get("extract"), "result": result})


@router.post("/store/{slug}/extract/ingest")
async def extract_ingest_and_rerun(request: Request, slug: str, files: list[UploadFile]):
    from living_evidence.tools.ingest.run import run_ingest

    store = _store_dir(request, slug)
    dest = store / "fulltext" / "ingest"
    dest.mkdir(parents=True, exist_ok=True)
    for f in files:
        if f.filename:
            (dest / Path(f.filename).name).write_bytes(await f.read())

    ingest_result = run_ingest(str(store))
    state = load_state(store)
    save_state(state, store)
    checkpoint_after(state, store, "ingest",
                     config={"dry_run": False},
                     counts={k: len(v) for k, v in ingest_result.items() if isinstance(v, list)},
                     now=_now())

    state, extract_result = _run_extract(request, store)
    return _render(request, slug, "extract", "stages/extract.html",
                   {"phase": state.phases.get("extract"), "result": extract_result,
                    "ingest_result": ingest_result})


# ---- review -----------------------------------------------------------------

@router.get("/store/{slug}/review")
def review_page(request: Request, slug: str):
    store = _store_dir(request, slug)
    review_files = sorted(store.glob("review-*.html"))
    return _render(request, slug, "review", "stages/review.html",
                   {"review_html": review_files[0].name if review_files else None, "imported": None})


@router.post("/store/{slug}/review/generate")
def review_generate(request: Request, slug: str):
    from living_evidence.tools.review.generate import generate_review_html
    store = _store_dir(request, slug)
    generate_review_html(str(store), slug=slug)
    return RedirectResponse(f"/store/{slug}/review", status_code=303)


@router.post("/store/{slug}/review/import")
async def review_import(request: Request, slug: str, file: UploadFile):
    from living_evidence.tools.review.reviews_io import import_reviews, reviews_path
    from living_evidence.tools.review.overlay import Overlay
    from living_evidence.tools.schema.mdio import read_node
    from living_evidence.tools.state.ledger import record_review

    store = _store_dir(request, slug)
    tmp = store / f".reviews-upload-{slug}.json"
    tmp.write_bytes(await file.read())
    try:
        counts = import_reviews(str(store), str(tmp), slug=slug)
    finally:
        tmp.unlink(missing_ok=True)

    present = set()
    for cf in (store / "claims").glob("c_*.json"):
        present.add(read_node(cf).content_key)
    present.discard(None)
    ov = Overlay.load(reviews_path(store, slug))
    rollup = ov.rollup(present)

    state = load_state(store)
    record_review(state, rollup, now=_now())
    save_state(state, store)
    checkpoint_after(state, store, "reviews-import", config={"file": file.filename}, counts=rollup, now=_now())

    review_files = sorted(store.glob("review-*.html"))
    return _render(request, slug, "review", "stages/review.html",
                   {"review_html": review_files[0].name if review_files else None,
                    "imported": {"counts": counts, "rollup": rollup}})


# ---- normalize / canonicalize / mismatch / fidelity / dashboard -----------

@router.get("/store/{slug}/normalize")
def normalize_page(request: Request, slug: str):
    store = _store_dir(request, slug)
    state = load_state(store)
    return _render(request, slug, "normalize", "stages/normalize.html",
                   {"phase": state.phases.get("normalize"), "result": None})


@router.post("/store/{slug}/normalize")
def normalize_run(request: Request, slug: str, bioportal: bool = Form(False)):
    from living_evidence.tools.pipeline.normalize_run import run_normalize
    from living_evidence.tools.state.ledger import record_normalize

    store = _store_dir(request, slug)
    cfg = _config(request)
    if bioportal:
        cfg.setdefault("normalize", {})["bioportal_first"] = True
    api_key = cfg.get("openrouter_api_key")
    if not api_key:
        raise HTTPException(400, "openrouter_api_key not set; normalization needs an LLM backend")
    normalizer = _build_normalizer(cfg, api_key)
    result = run_normalize(str(store), normalizer)

    state = load_state(store)
    record_normalize(state, result, now=_now())
    save_state(state, store)
    nz = cfg.get("normalize", {})
    checkpoint_after(state, store, "normalize",
                     config={"dual": bool(nz.get("dual")), "model": nz.get("model"),
                             "a_model": nz.get("a_model"), "b_model": nz.get("b_model"),
                             "bioportal_first": bool(nz.get("bioportal_first"))},
                     counts=result, now=_now())
    return _render(request, slug, "normalize", "stages/normalize.html",
                   {"phase": state.phases.get("normalize"), "result": result})


@router.get("/store/{slug}/canonicalize")
def canonicalize_page(request: Request, slug: str):
    store = _store_dir(request, slug)
    state = load_state(store)
    return _render(request, slug, "canonicalize", "stages/canonicalize.html",
                   {"phase": state.phases.get("aggregate"), "result": None})


@router.post("/store/{slug}/canonicalize")
def canonicalize_run(request: Request, slug: str, hierarchical: bool = Form(False)):
    from living_evidence.tools.canonical.rollup import build_canonical_questions
    from living_evidence.tools.state.ledger import record_aggregate

    store = _store_dir(request, slug)
    result = build_canonical_questions(str(store), hierarchical=hierarchical)
    state = load_state(store)
    record_aggregate(state, result, now=_now())
    save_state(state, store)
    checkpoint_after(state, store, "canonicalize", config={"hierarchical": hierarchical},
                     counts=result, now=_now())
    return _render(request, slug, "canonicalize", "stages/canonicalize.html",
                   {"phase": state.phases.get("aggregate"), "result": result})


@router.get("/store/{slug}/mismatch")
def mismatch_page(request: Request, slug: str):
    store = _store_dir(request, slug)
    state = load_state(store)
    return _render(request, slug, "mismatch", "stages/mismatch.html",
                   {"phase": state.phases.get("mismatch"), "result": None})


@router.post("/store/{slug}/mismatch")
def mismatch_run(request: Request, slug: str, threshold: float = Form(0.25)):
    from living_evidence.tools.mismatch.compute import build_distance_map
    from living_evidence.tools.mismatch.cluster import build_clusters
    from living_evidence.tools.state.ledger import record_mismatch

    store = _store_dir(request, slug)
    dmap = build_distance_map(str(store))
    clus = build_clusters(str(store), threshold=threshold)
    out = {"pairs": dmap["pairs"], "clusters": clus["clusters"], "threshold": clus["threshold"]}
    mm_dir = store / "mismatch"
    mm_dir.mkdir(parents=True, exist_ok=True)
    (mm_dir / "map.json").write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    conflicting = sum(1 for c in clus["clusters"] if c.get("agreement", {}).get("verdict") == "conflicting")
    result = {"pairs": len(dmap["pairs"]), "clusters": len(clus["clusters"]), "conflicting_clusters": conflicting}

    state = load_state(store)
    record_mismatch(state, result, now=_now())
    save_state(state, store)
    checkpoint_after(state, store, "mismatch", config={"threshold": threshold}, counts=result, now=_now())
    return _render(request, slug, "mismatch", "stages/mismatch.html",
                   {"phase": state.phases.get("mismatch"), "result": result})


@router.get("/store/{slug}/fidelity")
def fidelity_page(request: Request, slug: str):
    store = _store_dir(request, slug)
    state = load_state(store)
    return _render(request, slug, "fidelity", "stages/fidelity.html",
                   {"phase": state.phases.get("fidelity"), "result": None})


@router.post("/store/{slug}/fidelity")
def fidelity_run(request: Request, slug: str):
    from living_evidence.tools.fidelity.run import run_fidelity
    from living_evidence.tools.fidelity.judge import FakeFidelityJudge
    from living_evidence.tools.state.ledger import record_fidelity

    store = _store_dir(request, slug)
    cfg = _config(request)
    or_key = cfg.get("openrouter_api_key")
    judge_state = "on"
    fc = {}
    if or_key:
        from living_evidence.agent.openrouter_fidelity import OpenRouterFidelityJudge
        fc = cfg.get("fidelity_judge", {})
        judge = OpenRouterFidelityJudge(or_key, fc.get("model", "anthropic/claude-sonnet-4.6"))
    else:
        judge = FakeFidelityJudge()
        judge_state = "off"

    result = run_fidelity(str(store), judge, now=_now())
    state = load_state(store)
    record_fidelity(state, result, now=_now())
    save_state(state, store)
    checkpoint_after(state, store, "fidelity",
                     config={"judge": judge_state, "model": fc.get("model") if or_key else None},
                     counts=result, now=_now())
    result["judge"] = judge_state
    return _render(request, slug, "fidelity", "stages/fidelity.html",
                   {"phase": state.phases.get("fidelity"), "result": result})


@router.get("/store/{slug}/dashboard")
def dashboard_page(request: Request, slug: str):
    store = _store_dir(request, slug)
    has_dashboard = (store / "dashboard.html").exists()
    return _render(request, slug, "dashboard", "stages/dashboard.html",
                   {"has_dashboard": has_dashboard, "result": None})


@router.post("/store/{slug}/dashboard")
def dashboard_run(request: Request, slug: str):
    from living_evidence.tools.dashboard.build import build_dashboard
    store = _store_dir(request, slug)
    result = build_dashboard(str(store))
    return _render(request, slug, "dashboard", "stages/dashboard.html",
                   {"has_dashboard": True, "result": result})
