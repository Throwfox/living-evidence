"""Thin wrapper pages over the remaining pipeline stages: find, extract
(+ the manual-PDF-drop workflow), review, normalize, canonicalize, mismatch,
fidelity, dashboard. Each stage calls the same runner function + builds the
same LLM client objects `schema/cli.py` does from config.json, and records
a checkpoint afterward via the same `checkpoint_after` helper the CLI uses.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse

from living_evidence.tools.pipeline.extract_status import extract_status
from living_evidence.tools.progress import _noop
from living_evidence.tools.schema.cli import _build_normalizer, checkpoint_after
from living_evidence.tools.schema.mdio import read_node
from living_evidence.tools.state.io import load_state, save_state, state_path
from living_evidence.webapp.jobs import Job, JobBusy
from living_evidence.webapp.versioning import version_rows as _version_rows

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
    state = load_state(_store_dir(request, slug))
    base_ctx = {"slug": slug, "project_name": state.project_name,
                "active": active, "current_path": str(request.url.path)}
    base_ctx.update(ctx)
    if ctx.get("version_rows"):
        from living_evidence.tools.state.checkpoint import reconcile_checkpoint_catalog
        reconcile_checkpoint_catalog(_store_dir(request, slug), state)
        base_ctx["version_rows"] = _versions(state, [(row["label"], row["phase"])
                                                    for row in ctx["version_rows"]])
    return request.app.state.templates.TemplateResponse(request, template, base_ctx)


def _versions(state, rows: list[tuple[str, str]]) -> list[dict]:
    return _version_rows(state, rows)


# ---- background jobs (find, extract) ----------------------------------------

def _busy_message(job: Job) -> str:
    return (f"{job.stage.capitalize()} is already running for this store -- wait for it "
            "to finish before starting another run.")


def _ensure_idle(request: Request, slug: str) -> None:
    """Refuse a store-mutating action while a background job writes the store."""
    job = request.app.state.jobs.running(slug)
    if job is not None:
        raise HTTPException(409, _busy_message(job))


def _launch(request: Request, slug: str, stage: str, page: str, store: Path, run):
    try:
        request.app.state.jobs.start(slug, stage, store, run)
    except JobBusy as busy:
        return RedirectResponse(f"/store/{slug}/{page}?warning={quote(_busy_message(busy.job))}",
                                status_code=303)
    return RedirectResponse(f"/store/{slug}/{page}", status_code=303)


def _read_frame(store: Path) -> dict | None:
    try:
        frame = json.loads((store / ".progress.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return frame if isinstance(frame, dict) else None


def _job_context(request: Request, slug: str, stage: str) -> dict:
    """`job_running`: any job on this store (drives the progress panel).
    `job_finished`: this stage's last finished job, whose result/error is shown."""
    jobs = request.app.state.jobs
    job = jobs.get(slug)
    finished = job if job is not None and job.done and job.stage == stage else None
    return {"job_running": jobs.running(slug), "job_finished": finished,
            "job_error": finished.error if finished else None,
            "job_payload": finished.result if finished and not finished.error else None}


EXTRACT_STATUS_LABELS = {
    "in_progress": "In progress", "needs_fulltext": "Needs full text",
    "fulltext_error": "Full-text fetch failed", "fulltext_ready": "Full text ready",
    "pending": "Not run yet", "partial": "Partially extracted", "extracted": "Extracted",
}


@router.get("/store/{slug}/progress")
def progress(request: Request, slug: str):
    """Polled every ~2 s while a job runs. Reads ONLY the .progress.json
    heartbeat: on Windows a reader holding a file open makes the writer's
    atomic replace fail, so polling must never touch files the run writes
    (state.json, studies, claims). Per-paper status rides in frame.outcomes."""
    store = _store_dir(request, slug)
    job = request.app.state.jobs.get(slug)
    if job is None:
        return {"running": False, "stage": None}
    frame = _read_frame(store)
    age = None
    if frame and frame.get("updated"):
        try:
            age = round(max(0.0, time.time() - datetime.fromisoformat(frame["updated"]).timestamp()), 1)
        except (TypeError, ValueError):
            pass
    return {"running": not job.done, "stage": job.stage, "done": job.done, "error": job.error,
            "elapsed_s": round(job.elapsed(), 1), "frame": frame, "frame_age_s": age}


def _save_unique_upload(directory: Path, filename: str, raw: bytes) -> Path:
    """Sanitize and save an upload without a check-then-write race."""
    name = Path(filename).name
    candidate = directory / name
    counter = 1
    while True:
        try:
            with candidate.open("xb") as stream:
                stream.write(raw)
            return candidate
        except FileExistsError:
            candidate = directory / f"{Path(name).stem}-{counter}{Path(name).suffix}"
            counter += 1


def _papers(store: Path, dirname: str) -> list[dict]:
    """List every study under `<store>/<dirname>/` for display: id, title,
    abstract text (`body`), and verification note -- lets a human see with
    their own eyes whether what was found is an abstract or a full paper."""
    out = []
    d = store / dirname
    if not d.is_dir():
        return out
    for f in sorted(d.glob("*.json")):
        try:
            study = read_node(f)
        except (ValueError, OSError):
            continue
        rel = study.relevance
        out.append({
            "study_id": study.study_id, "title": study.title or "(untitled)",
            "body": study.body or "(no abstract text captured)",
            "verification_note": study.verification.note if study.verification else None,
            # the screening reason, one line per reviewer ("A(0.95): ... | B(1.0): ...")
            "reason_lines": [x.strip() for x in (rel.reason or "").split(" | ") if x.strip()] if rel else [],
            "confidence_pct": (round(rel.confidence * 100)
                               if rel and rel.confidence is not None else None),
            "screening_method": rel.screening_method if rel else None,
            "needs_review": study.needs_review, "review_reasons": study.review_reasons,
            "screening_input": study.screening_input,
            "screening_input_sha256": study.screening_input_sha256,
        })
    return out


# ---- find -----------------------------------------------------------------

FIND_DESCRIPTION = ("Searches PubMed + ClinicalTrials.gov for your query -- plus Embase and Web of "
                    "Science when you give them a query -- screens every result against your "
                    "protocol with an AI relevance judge, and citation-gates each one. Papers found "
                    "in several databases are merged. Only title + abstract are looked at here -- "
                    "full text is fetched later, during Extract, and only for studies that end up "
                    "accepted.")

OFFLINE_DEMO_RESULT = {
    "total": 4,
    "trials": 1,
    "accepted": 2,
    "queued": 1,
    "rejected": 1,
    "flagged": 1,
}

OFFLINE_DEMO_STUDIES = {
    "accepted": [
        {
            "study_id": "DEMO-ACC-001",
            "title": "[DEMO] GLP-1 receptor agonists and cancer outcomes in adults",
            "body": "[Synthetic abstract for local UI testing. This is not a real paper.] "
                    "A mock cohort study description used to preview the accepted-study layout.",
            "verification_note": None,
            "needs_review": True,
            "review_reasons": ["demo screening flag"],
            "screening_input": None,
            "screening_input_sha256": None,
        },
        {
            "study_id": "DEMO-ACC-002",
            "title": "[DEMO] Comparative safety of glucose-lowering therapies",
            "body": "[Synthetic abstract for local UI testing. This is not a real paper.] "
                    "A second mock study used to preview the accepted-study layout.",
            "verification_note": None,
            "needs_review": False,
            "review_reasons": [],
            "screening_input": None,
            "screening_input_sha256": None,
        },
    ],
    "queued": [
        {
            "study_id": "DEMO-QUEUE-001",
            "title": "[DEMO] Unverified citation example for the queue",
            "body": "[Synthetic abstract for local UI testing. This is not a real paper.] "
                    "This sample previews the citation decision queue.",
            "verification_note": "Demo only: sample citation intentionally awaits a decision.",
            "needs_review": False,
            "review_reasons": [],
            "screening_input": {
                "protocol": "Synthetic demo protocol",
                "search_scope": "Local preview only",
                "title": "[DEMO] Unverified citation example for the queue",
                "abstract": "[Synthetic abstract; not a real paper.]",
            },
            "screening_input_sha256": "demo-only",
        },
    ],
    "rejected": [
        {
            "study_id": "DEMO-REJ-001",
            "title": "[DEMO] Out-of-scope study example",
            "body": "[Synthetic abstract for local UI testing. This is not a real paper.] "
                    "This sample previews the read-only rejected-study layout.",
            "verification_note": None,
            "needs_review": False,
            "review_reasons": [],
            "screening_input": None,
            "screening_input_sha256": None,
        },
    ],
}


# Databases the Find page can search, in display order: (key, label, hint).
FIND_DATABASES = [
    ("pubmed", "PubMed", "uses the search query"),
    ("clinicaltrials", "ClinicalTrials.gov", "same query, filters dropped; skipped under RWD focus"),
    ("embase", "Embase", "uses the Embase query"),
    ("wos", "Web of Science", "uses the WoS query"),
]
_FIND_DB_KEYS = [key for key, _, _ in FIND_DATABASES]
_FIND_DB_LABELS = {key: label for key, label, _ in FIND_DATABASES}


def _legacy_databases(embase_query: str, wos_query: str) -> list[str]:
    """The pre-checkbox behaviour: PubMed + ClinicalTrials.gov, plus Embase /
    WoS whenever they have a query."""
    return ["pubmed", "clinicaltrials"] + [db for db, q in (("embase", embase_query),
                                                         ("wos", wos_query)) if q.strip()]


def _default_databases(state) -> list[str]:
    """The last run's selection; before any run, the legacy default over the
    queries saved from the protocol."""
    if state.find_databases:
        return [db for db in _FIND_DB_KEYS if db in state.find_databases]
    return _legacy_databases(state.source_queries.get("embase", ""),
                             state.source_queries.get("wos", ""))


def _database_problem(selected: list[str], query: str, embase_query: str,
                      wos_query: str) -> str | None:
    """Why this database selection can't run, or None."""
    if not selected:
        return "Select at least one database to search."
    query_for = {"pubmed": query, "clinicaltrials": query, "embase": embase_query, "wos": wos_query}
    missing = [_FIND_DB_LABELS[db] for db in selected if not query_for[db].strip()]
    if not missing:
        return None
    verb = "is selected but has" if len(missing) == 1 else "are selected but have"
    return (f"{' and '.join(missing)} {verb} no query -- fill in its query box or untick it.")


def _find_context(request: Request, store: Path, state, default_query: str, result, warning=None):
    return {"phase": state.phases.get("find"), "default_query": default_query, "result": result,
            "find_databases": FIND_DATABASES, "selected_databases": _default_databases(state),
            "source_queries": dict(state.source_queries),
            # saved from the protocol for databases Find has no search for (shown, not run)
            "unsearched_queries": {k: v for k, v in state.source_queries.items()
                                   if k not in ("embase", "wos")},
            "description": FIND_DESCRIPTION, "warning": warning,
            "version_rows": _versions(state, [("Find (this stage)", "find")]),
            "accepted": _papers(store, "studies"), "queued": _papers(store, "_queue"),
            "rejected": _papers(store, "_rejected")}


def _find_next_stage(slug: str, result: dict) -> dict:
    if result.get("queued", 0):
        return {"message": (f"{result['queued']} paper(s) are queued below with an unverifiable "
                            "citation -- accept or reject them before moving on, or move on now and "
                            "come back later."),
                "links": [("Go to Extract anyway", f"/store/{slug}/extract")]}
    return {"message": "Find is done. Move on to pull claims out of what was accepted.",
            "links": [("Go to Extract", f"/store/{slug}/extract")]}


@router.get("/store/{slug}/find")
def find_page(request: Request, slug: str, warning: str | None = None):
    store = _store_dir(request, slug)
    state = load_state(store)
    jc = _job_context(request, slug, "find")
    payload = jc["job_payload"]
    result = payload["result"] if payload else None
    default_query = ((payload or {}).get("query") or state.query
                     or (state.protocol.scope_string if state.protocol else ""))
    ctx = _find_context(request, store, state, default_query, result, warning)
    ctx.update(jc)
    if result:
        ctx["next_stage"] = _find_next_stage(slug, result)
    return _render(request, slug, "find", "stages/find.html", ctx)


@router.post("/store/{slug}/find")
def find_run(request: Request, slug: str, query: str = Form(""), retmax: int = Form(25),
             focus: str = Form(""), embase_query: str = Form(""), wos_query: str = Form(""),
             mode: str = Form("live"), databases: list[str] = Form([]),
             databases_submitted: str = Form("")):
    store = _store_dir(request, slug)
    if mode == "offline_demo":
        state = load_state(store)
        ctx = _find_context(request, store, state, query, OFFLINE_DEMO_RESULT)
        ctx.update(OFFLINE_DEMO_STUDIES)
        ctx.update(_job_context(request, slug, "find"))
        ctx["offline_demo"] = True
        return _render(request, slug, "find", "stages/find.html", ctx)
    if mode != "live":
        raise HTTPException(400, f"unsupported find mode {mode!r}")
    # `databases_submitted` marks a form with the checkboxes, so "none ticked"
    # is told apart from a client that predates them (legacy default).
    if not databases_submitted:
        databases = _legacy_databases(embase_query, wos_query)
    selected = [db for db in _FIND_DB_KEYS if db in databases]
    problem = _database_problem(selected, query, embase_query, wos_query)
    if problem:
        return RedirectResponse(f"/store/{slug}/find?warning={quote(problem)}", status_code=303)
    cfg = _config(request)
    if not cfg.get("citation_verify_cmd"):
        raise HTTPException(400, "citation_verify_cmd not set in config.json (gate is mandatory)")
    config_path = request.app.state.config_path
    return _launch(request, slug, "find", "find", store, lambda on_progress: {
        "query": query,
        "result": _run_find(cfg, config_path, store, query, retmax, focus, embase_query,
                            wos_query, on_progress, databases=selected)})


def _run_find(cfg: dict, config_path: Path, store: Path, query: str, retmax: int, focus: str,
              embase_query: str, wos_query: str, on_progress=_noop,
              databases: list[str] | None = None) -> dict:
    """Search the ticked `databases` (default: the legacy selection), then
    screen + citation-gate the merged results."""
    from living_evidence.tools.sources import pubmed, clinicaltrials
    from living_evidence.tools.sources import pubmed_diagnose as _diagnose
    from living_evidence.tools.digest.gate import SubprocessGate
    from living_evidence.tools.pipeline import find_digest as _find_digest
    from living_evidence.tools.find.relevance import ScreeningProtocol
    from living_evidence.tools.sources.design import resolve_excluded_tiers, resolve_focus_name
    from living_evidence.tools.state.ledger import record_run

    gate_cmd = cfg["citation_verify_cmd"]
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
    if databases is None:
        databases = _legacy_databases(embase_query, wos_query)
    fetch_trials = "clinicaltrials" in databases and resolve_focus_name(focus, explicit) != "rwd"

    def _step(detail: str) -> None:
        on_progress({"phase": "find", "stage": "search", "detail": detail})

    api_key = cfg.get("ncbi_api_key")
    retrieval_audit = {}
    records = []
    if "pubmed" in databases:
        _step("Searching PubMed")
        records = pubmed.search_pubmed(query, retmax=retmax, api_key=api_key,
                                       audit=retrieval_audit)
    if fetch_trials:
        _step("Searching ClinicalTrials.gov")
    trials = (clinicaltrials.search_clinicaltrials(query, page_size=retmax) if fetch_trials else [])
    # Embase / WoS (optional, each fail-open) - same call `LE find` makes.
    import os
    from living_evidence.tools.intent.literature_search import resolve_literature_search_home
    from living_evidence.tools.sources import literature_search_sources as _lss
    extra_queries = {"embase": embase_query, "wos": wos_query}
    to_search = {k: (q if k in databases else "") for k, q in extra_queries.items()}
    searched = [_FIND_DB_LABELS[key] for key in ("embase", "wos") if to_search[key].strip()]
    if searched:
        _step("Searching " + " + ".join(searched))
    extra_records, extra_counts, extra_errors = _lss.fetch_extra_records(
        to_search, home=resolve_literature_search_home(cfg, config_path, env=os.environ),
        retmax=retmax)
    source_counts = {**({"pubmed": len(records)} if "pubmed" in databases else {}),
                     **({"clinicaltrials": len(trials)} if fetch_trials else {}), **extra_counts}
    records = records + extra_records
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
                                                                       _find_digest.DEFAULT_REVIEW_MIN_CONFIDENCE),
                                          retrieval_audit=retrieval_audit,
                                          on_progress=on_progress)
    result["sources"] = source_counts
    if extra_errors:
        result["source_errors"] = extra_errors
    diag = None
    if ("pubmed" in databases and source_counts.get("pubmed") == 0 and query.strip()
            and not retrieval_audit.get("requested_ids")):
        # An empty PubMed search is otherwise silent: say which clause emptied it.
        # Only when esearch itself found no ids (ids found but nothing fetched is a
        # different problem). Informational only -- it must never fail a Find run.
        try:
            _step("Checking why PubMed found nothing")
            diag = _diagnose.explain_zero_hits(query, api_key=api_key)
        except Exception:  # noqa: BLE001
            diag = None
    record_run(state, result, now=_now())
    state.find_databases = list(databases)
    # Remember what was submitted for the searched sources (a cleared box drops
    # that source); queries saved for sources Find doesn't search are kept.
    for src, text in extra_queries.items():
        if text.strip():
            state.source_queries[src] = text.strip()
        else:
            state.source_queries.pop(src, None)
    save_state(state, store)
    checkpoint_after(state, store, "find",
                     config={"retmax": retmax, "focus": focus,
                             "relevance_judge": cfg.get("relevance_judge") if or_key else None},
                     counts=result, now=_now())
    if diag:
        # Only on the returned job payload (the Find page card): kept out of the
        # lineage event and checkpoint counts, which copy `result` above.
        result["diagnostics"] = {"pubmed": diag}
    return result


def _queue_decision(request: Request, slug: str, study_id: str, note: str, decide):
    store = _store_dir(request, slug)
    busy = request.app.state.jobs.running(slug)
    if busy is not None:
        return RedirectResponse(f"/store/{slug}/find?warning={quote(_busy_message(busy))}",
                                status_code=303)
    try:
        decide(store, study_id, now=_now(), note=note.strip())
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return RedirectResponse(f"/store/{slug}/find", status_code=303)


@router.post("/store/{slug}/find/queue/accept")
def find_queue_accept(request: Request, slug: str, study_id: str = Form(...), note: str = Form("")):
    from living_evidence.tools.pipeline.queue_review import accept_queued_study
    return _queue_decision(request, slug, study_id, note, accept_queued_study)


@router.post("/store/{slug}/find/queue/reject")
def find_queue_reject(request: Request, slug: str, study_id: str = Form(...), note: str = Form("")):
    from living_evidence.tools.pipeline.queue_review import reject_queued_study
    return _queue_decision(request, slug, study_id, note, reject_queued_study)


# ---- extract (+ manual PDF drop-in workflow) -------------------------------

EXTRACT_DESCRIPTION = ("Reads every accepted study and pulls out its individual findings as "
                      "structured claims, using two LLM extractors reconciled by a judge, then "
                      "verifies each claim against the source text.")


@router.get("/store/{slug}/extract")
def extract_page(request: Request, slug: str, warning: str | None = None):
    store = _store_dir(request, slug)
    state = load_state(store)
    jc = _job_context(request, slug, "extract")
    payload = jc["job_payload"]
    result = payload["result"] if payload else None
    running = jc["job_running"]
    frame = _read_frame(store) if running is not None and running.stage == "extract" else None
    ctx = {"phase": state.phases.get("extract"), "result": result, "warning": warning,
           "ingest_result": payload.get("ingest_result") if payload else None,
           "description": EXTRACT_DESCRIPTION,
           "status": extract_status(store, current_study_id=(frame or {}).get("item")),
           "status_labels": EXTRACT_STATUS_LABELS,
           "version_rows": _versions(state, [("Extract (this stage)", "extract"),
                                             ("Find (upstream)", "find")]),
           **jc}
    if result:
        ctx["next_stage"] = _extract_next_stage(slug, result)
    return _render(request, slug, "extract", "stages/extract.html", ctx)


def _require_extract_backend(cfg: dict) -> None:
    if not cfg.get("openrouter_api_key"):
        raise HTTPException(400, "openrouter_api_key not set; extraction needs an LLM backend")


def _run_extract(cfg: dict, store: Path, on_progress=_noop):
    from living_evidence.tools.pipeline.extract_run import run_extract
    from living_evidence.tools.sources import pubmed
    from living_evidence.tools.state.ledger import record_extract

    or_key = cfg.get("openrouter_api_key")
    if not or_key:
        raise HTTPException(400, "openrouter_api_key not set; extraction needs an LLM backend")
    api_key = cfg.get("ncbi_api_key")

    state = load_state(store)
    scope = state.protocol.scope_string if state.protocol else None

    from living_evidence.agent.dual_extractor import DualExtractorReconciler
    ex = cfg.get("extract", {})
    chunking = ex.get("chunking", {})
    extractor = DualExtractorReconciler(
        api_key=or_key, a_model=ex.get("extractor_a_model", "anthropic/claude-haiku-4.5"),
        b_model=ex.get("extractor_b_model", "google/gemini-3-flash-preview"),
        judge_model=ex.get("judge_model", "anthropic/claude-sonnet-4.6"),
        max_chunk_chars=int(chunking.get("max_chars", 12000)),
        overlap_chars=int(chunking.get("overlap_chars", 1200)),
        max_chunks=int(chunking.get("max_chunks", 64)))

    from living_evidence.agent.dual_verifier import DualVerifier
    vf = cfg.get("verify", {})
    verifier = None if vf.get("enabled") is False else DualVerifier(
        api_key=or_key,
        verifier_a_model=vf.get("verifier_a_model", ex.get("extractor_a_model", "anthropic/claude-haiku-4.5")),
        verifier_b_model=vf.get("verifier_b_model", ex.get("extractor_b_model", "google/gemini-3-flash-preview")),
        judge_model=vf.get("judge_model", ex.get("judge_model", "anthropic/claude-sonnet-4.6")))

    result = run_extract(str(store), extractor, scope=scope, fetch=pubmed._default_fetch,
                         api_key=api_key, verifier=verifier,
                         unpaywall_email=cfg.get("unpaywall_email"), on_progress=on_progress)
    record_extract(state, result, now=_now())
    save_state(state, store)
    checkpoint_after(state, store, "extract",
                     config={"extractor_a_model": ex.get("extractor_a_model", "anthropic/claude-haiku-4.5"),
                             "extractor_b_model": ex.get("extractor_b_model", "google/gemini-3-flash-preview"),
                             "judge_model": ex.get("judge_model", "anthropic/claude-sonnet-4.6"),
                             "chunking": chunking,
                             "verify_enabled": vf.get("enabled") is not False},
                     counts=result, now=_now())
    return state, result


def _extract_next_stage(slug: str, result: dict) -> dict:
    if result.get("fulltext_errors"):
        return {"message": (f"{len(result['fulltext_errors'])} full-text acquisitions failed "
                            "transiently or technically; retry Extract before treating this "
                            "stage as complete."),
                "links": [("Review available claims", f"/store/{slug}/review")]}
    if result.get("needs_fulltext"):
        return {"message": (f"{len(result['needs_fulltext'])} studies need full text -- drop PDFs "
                            "below, or move on and come back later."),
                "links": [("Review (optional)", f"/store/{slug}/review"),
                         ("Normalize", f"/store/{slug}/normalize")]}
    return {"message": "Extract is done. Optionally review the claims, or move straight to Normalize.",
           "links": [("Review (optional)", f"/store/{slug}/review"),
                     ("Normalize", f"/store/{slug}/normalize")]}


@router.post("/store/{slug}/extract")
def extract_run(request: Request, slug: str):
    store = _store_dir(request, slug)
    cfg = _config(request)
    _require_extract_backend(cfg)
    return _launch(request, slug, "extract", "extract", store,
                   lambda on_progress: {"result": _run_extract(cfg, store, on_progress)[1]})


@router.post("/store/{slug}/extract/ingest")
async def extract_ingest_and_rerun(request: Request, slug: str, files: list[UploadFile]):
    store = _store_dir(request, slug)
    cfg = _config(request)
    _require_extract_backend(cfg)
    busy = request.app.state.jobs.running(slug)
    if busy is not None:  # don't drop new PDFs into a store a run is reading
        return RedirectResponse(f"/store/{slug}/extract?warning={quote(_busy_message(busy))}",
                                status_code=303)
    dest = store / "fulltext" / "ingest"
    dest.mkdir(parents=True, exist_ok=True)
    for f in files:
        if f.filename:
            _save_unique_upload(dest, f.filename, await f.read())
    return _launch(request, slug, "extract", "extract", store,
                   lambda on_progress: _ingest_then_extract(cfg, store, on_progress))


def _ingest_then_extract(cfg: dict, store: Path, on_progress=_noop) -> dict:
    from living_evidence.tools.ingest.run import run_ingest

    on_progress({"phase": "extract", "stage": "ingest", "detail": "converting uploaded PDFs"})
    ingest_result = run_ingest(str(store))
    state = load_state(store)
    save_state(state, store)
    checkpoint_after(state, store, "ingest",
                     config={"dry_run": False},
                     counts={k: len(v) for k, v in ingest_result.items() if isinstance(v, list)},
                     now=_now())
    return {"result": _run_extract(cfg, store, on_progress)[1], "ingest_result": ingest_result}


# ---- review -----------------------------------------------------------------

REVIEW_DESCRIPTION = ("Optional human check of what Extract pulled out. Generate a review page, "
                     "mark claims there, export, and import the results back -- or skip this "
                     "entirely and go straight to Normalize.")


@router.get("/store/{slug}/review")
def review_page(request: Request, slug: str):
    store = _store_dir(request, slug)
    review_files = sorted(store.glob("review-*.html"))
    return _render(request, slug, "review", "stages/review.html",
                   {"review_html": review_files[0].name if review_files else None, "imported": None,
                    "description": REVIEW_DESCRIPTION})


@router.post("/store/{slug}/review/generate")
def review_generate(request: Request, slug: str):
    from living_evidence.tools.review.generate import generate_review_html
    store = _store_dir(request, slug)
    _ensure_idle(request, slug)
    generate_review_html(str(store), slug=slug)
    return RedirectResponse(f"/store/{slug}/review", status_code=303)


@router.post("/store/{slug}/review/import")
async def review_import(request: Request, slug: str, file: UploadFile):
    from living_evidence.tools.review.reviews_io import import_reviews, reviews_path
    from living_evidence.tools.review.overlay import Overlay
    from living_evidence.tools.schema.mdio import read_node
    from living_evidence.tools.state.ledger import record_review

    store = _store_dir(request, slug)
    _ensure_idle(request, slug)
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
                    "imported": {"counts": counts, "rollup": rollup}, "description": REVIEW_DESCRIPTION,
                    "next_stage": {"message": "Reviews imported. Move on to Normalize.",
                                   "links": [("Normalize", f"/store/{slug}/normalize")]}})


# ---- normalize / canonicalize / mismatch / fidelity / dashboard -----------

NORMALIZE_DESCRIPTION = ("Maps each claim's facets (population/intervention/comparator/outcome) to "
                        "canonical vocabulary codes, so claims that used different wording for the "
                        "same concept can be compared like-for-like.")


@router.get("/store/{slug}/normalize")
def normalize_page(request: Request, slug: str, warning: str | None = None):
    store = _store_dir(request, slug)
    state = load_state(store)
    return _render(request, slug, "normalize", "stages/normalize.html",
                   {"phase": state.phases.get("normalize"), "result": None, "warning": warning,
                    "description": NORMALIZE_DESCRIPTION,
                    "version_rows": _versions(state, [("Normalize (this stage)", "normalize"),
                                                       ("Extract (upstream)", "extract")])})


def _run_normalize(request: Request, store: Path, bioportal: bool = False):
    from living_evidence.tools.pipeline.normalize_run import run_normalize
    from living_evidence.tools.state.ledger import record_normalize

    from living_evidence.tools.schema.cli import _llm_backend_key, _LLM_BACKEND_KEY_FIELD

    cfg = _config(request)
    if bioportal:
        cfg.setdefault("normalize", {})["bioportal_first"] = True
    backend, api_key = _llm_backend_key(cfg)
    if not api_key:
        key_field = _LLM_BACKEND_KEY_FIELD.get(backend, "openrouter_api_key")
        raise HTTPException(400, f"{key_field} not set; normalization needs an LLM backend")
    normalizer = _build_normalizer(cfg, api_key)
    result = run_normalize(str(store), normalizer, run_config=cfg.get("normalize", {}))

    state = load_state(store)
    record_normalize(state, result, now=_now())
    save_state(state, store)
    nz = cfg.get("normalize", {})
    checkpoint_after(state, store, "normalize",
                     config={"dual": bool(nz.get("dual")), "model": nz.get("model"),
                             "a_model": nz.get("a_model"), "b_model": nz.get("b_model"),
                             "bioportal_first": bool(nz.get("bioportal_first")),
                             "llm_backend": backend, "resilience": nz.get("resilience", {})},
                     counts=result, now=_now())
    return state, result


@router.post("/store/{slug}/normalize")
def normalize_run(request: Request, slug: str, bioportal: bool = Form(False)):
    store = _store_dir(request, slug)
    _ensure_idle(request, slug)
    state, result = _run_normalize(request, store, bioportal=bioportal)
    return _render(request, slug, "normalize", "stages/normalize.html",
                   {"phase": state.phases.get("normalize"), "result": result,
                    "description": NORMALIZE_DESCRIPTION,
                    "version_rows": _versions(state, [("Normalize (this stage)", "normalize"),
                                                       ("Extract (upstream)", "extract")]),
                    "next_stage": ({"message": "Normalize passed the completion gate. Move on to Canonicalize.",
                                    "links": [("Canonicalize", f"/store/{slug}/canonicalize")]}
                                   if result.get("completion_gate_passed") else
                                   {"message": "Normalize is incomplete. Review the result and resume Normalize; Canonicalize is blocked.",
                                    "links": [("Run Normalize again", f"/store/{slug}/normalize")]})})


CANONICALIZE_DESCRIPTION = (
    "Builds PICO-grained CanonicalQuestion navigation groups while retaining "
    "contrast/time/analysis-specific quantitative compatibility groups. Numeric "
    "synthesis may combine Estimates only within one compatibility group.")


@router.get("/store/{slug}/canonicalize")
def canonicalize_page(request: Request, slug: str, warning: str | None = None):
    store = _store_dir(request, slug)
    state = load_state(store)
    return _render(request, slug, "canonicalize", "stages/canonicalize.html",
                   {"phase": state.phases.get("aggregate"), "result": None, "warning": warning,
                    "description": CANONICALIZE_DESCRIPTION,
                    "version_rows": _versions(state, [("Canonicalize (this stage)", "canonicalize"),
                                                       ("Normalize (upstream)", "normalize")])})


def _run_canonicalize(request: Request, store: Path, hierarchical: bool = False, roles: str = "",
                      allow_incomplete: bool = False, override_reason: str | None = None):
    from living_evidence.tools.canonical.rollup import build_canonical_questions
    from living_evidence.tools.claims.role import parse_roles
    from living_evidence.tools.state.ledger import record_aggregate

    try:
        role_set = parse_roles(roles)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    try:
        result = build_canonical_questions(
            str(store), hierarchical=hierarchical, roles=role_set,
            allow_incomplete=allow_incomplete, override_reason=override_reason)
    except Exception as exc:
        from living_evidence.tools.normalize.resilience import NormalizationGateError
        if isinstance(exc, NormalizationGateError):
            raise HTTPException(409, str(exc)) from exc
        raise
    state = load_state(store)
    record_aggregate(state, result, now=_now())
    save_state(state, store)
    checkpoint_after(state, store, "canonicalize",
                     config={"hierarchical": hierarchical, "roles": roles or "all",
                             "allow_incomplete": allow_incomplete,
                             "override_reason": override_reason if allow_incomplete else None},
                     counts=result, now=_now())
    return state, result


@router.post("/store/{slug}/canonicalize")
def canonicalize_run(request: Request, slug: str, hierarchical: bool = Form(False),
                     roles: str = Form(""), allow_incomplete: bool = Form(False),
                     override_reason: str = Form("")):
    store = _store_dir(request, slug)
    _ensure_idle(request, slug)
    state, result = _run_canonicalize(
        request, store, hierarchical=hierarchical, roles=roles,
        allow_incomplete=allow_incomplete, override_reason=override_reason)
    return _render(request, slug, "canonicalize", "stages/canonicalize.html",
                   {"phase": state.phases.get("aggregate"), "result": result,
                    "description": CANONICALIZE_DESCRIPTION,
                    "version_rows": _versions(state, [("Canonicalize (this stage)", "canonicalize"),
                                                       ("Normalize (upstream)", "normalize")]),
                    "next_stage": {"message": "Canonicalize is done. Move on to Mismatch.",
                                   "links": [("Mismatch", f"/store/{slug}/mismatch")]}})


MISMATCH_DESCRIPTION = ("Computes a facet-by-facet distance between every pair of CanonicalQuestions "
                       "and groups the close ones into same-question clusters, so you can see where "
                       "studies agree or disagree. Lower threshold = stricter about what counts as "
                       "\"the same question\".")


def _picos_options(store: Path) -> dict:
    from living_evidence.tools.mismatch.picos_filter import available_picos_values
    return available_picos_values(store)


@router.get("/store/{slug}/mismatch")
def mismatch_page(request: Request, slug: str, warning: str | None = None):
    store = _store_dir(request, slug)
    state = load_state(store)
    return _render(request, slug, "mismatch", "stages/mismatch.html",
                   {"phase": state.phases.get("mismatch"), "result": None, "warning": warning,
                    "description": MISMATCH_DESCRIPTION, "filter_result": None,
                    "picos_options": _picos_options(store),
                    "version_rows": _versions(state, [("Mismatch (this stage)", "mismatch"),
                                                       ("Canonicalize (upstream)", "canonicalize")])})


def _run_mismatch(request: Request, store: Path, threshold: float = 0.25):
    from living_evidence.tools.mismatch.compute import build_distance_map
    from living_evidence.tools.mismatch.cluster import build_clusters
    from living_evidence.tools.state.ledger import record_mismatch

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
    checkpoint_after(state, store, "mismatch", config={"threshold": threshold, "mode": "cluster"},
                     counts=result, now=_now())
    return state, result


def _run_picos_filter(request: Request, store: Path, criteria: dict[str, list[str]]):
    from living_evidence.tools.mismatch.picos_filter import filter_by_picos
    from living_evidence.tools.state.ledger import record_mismatch

    result = filter_by_picos(str(store), criteria)
    mm_dir = store / "mismatch"
    mm_dir.mkdir(parents=True, exist_ok=True)
    (mm_dir / "filter.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n",
                                        encoding="utf-8")

    state = load_state(store)
    counts = {"total_questions": result["total_questions"]}
    record_mismatch(state, counts, now=_now())
    save_state(state, store)
    checkpoint_after(state, store, "mismatch", config={"mode": "filter", "criteria": result["criteria"]},
                     counts=counts, now=_now())
    return state, result


@router.post("/store/{slug}/mismatch")
def mismatch_run(request: Request, slug: str, threshold: float = Form(0.25), mode: str = Form("cluster"),
                 picos_population: list[str] = Form([]), picos_intervention: list[str] = Form([]),
                 picos_comparator: list[str] = Form([]), picos_outcome: list[str] = Form([])):
    store = _store_dir(request, slug)
    _ensure_idle(request, slug)

    if mode == "filter":
        criteria = {"population": picos_population, "intervention": picos_intervention,
                   "comparator": picos_comparator, "outcome": picos_outcome}
        state, filter_result = _run_picos_filter(request, store, criteria)
        return _render(request, slug, "mismatch", "stages/mismatch.html",
                       {"phase": state.phases.get("mismatch"), "result": None,
                        "filter_result": filter_result, "description": MISMATCH_DESCRIPTION,
                        "picos_options": _picos_options(store),
                        "version_rows": _versions(state, [("Mismatch (this stage)", "mismatch"),
                                                           ("Canonicalize (upstream)", "canonicalize")]),
                        "next_stage": {"message": "Filter applied. Move on to Fidelity.",
                                       "links": [("Fidelity", f"/store/{slug}/fidelity")]}})

    state, result = _run_mismatch(request, store, threshold=threshold)
    return _render(request, slug, "mismatch", "stages/mismatch.html",
                   {"phase": state.phases.get("mismatch"), "result": result, "filter_result": None,
                    "description": MISMATCH_DESCRIPTION, "picos_options": _picos_options(store),
                    "version_rows": _versions(state, [("Mismatch (this stage)", "mismatch"),
                                                       ("Canonicalize (upstream)", "canonicalize")]),
                    "next_stage": {"message": "Mismatch is done. Move on to Fidelity.",
                                   "links": [("Fidelity", f"/store/{slug}/fidelity")]}})


FIDELITY_DESCRIPTION = ("Compares each paper's headline (title + abstract) against what the full-text "
                       "claims actually support, and flags overclaiming, unsupported assertions, or "
                       "dropped caveats.")


@router.get("/store/{slug}/fidelity")
def fidelity_page(request: Request, slug: str, warning: str | None = None):
    store = _store_dir(request, slug)
    state = load_state(store)
    return _render(request, slug, "fidelity", "stages/fidelity.html",
                   {"phase": state.phases.get("fidelity"), "result": None, "warning": warning,
                    "description": FIDELITY_DESCRIPTION,
                    "version_rows": _versions(state, [("Fidelity (this stage)", "fidelity"),
                                                       ("Extract (upstream)", "extract")])})


def _run_fidelity(request: Request, store: Path):
    from living_evidence.tools.fidelity.run import run_fidelity
    from living_evidence.tools.fidelity.judge import FakeFidelityJudge
    from living_evidence.tools.state.ledger import record_fidelity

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
    return state, result


@router.post("/store/{slug}/fidelity")
def fidelity_run(request: Request, slug: str):
    store = _store_dir(request, slug)
    _ensure_idle(request, slug)
    state, result = _run_fidelity(request, store)
    return _render(request, slug, "fidelity", "stages/fidelity.html",
                   {"phase": state.phases.get("fidelity"), "result": result,
                    "description": FIDELITY_DESCRIPTION,
                    "version_rows": _versions(state, [("Fidelity (this stage)", "fidelity"),
                                                       ("Extract (upstream)", "extract")]),
                    "next_stage": {"message": "Fidelity is done. Move on to build the Dashboard.",
                                   "links": [("Dashboard", f"/store/{slug}/dashboard")]}})


DASHBOARD_DESCRIPTION = "Builds the final self-contained dashboard.html summarizing everything above."


@router.get("/store/{slug}/dashboard")
def dashboard_page(request: Request, slug: str):
    store = _store_dir(request, slug)
    has_dashboard = (store / "dashboard.html").exists()
    return _render(request, slug, "dashboard", "stages/dashboard.html",
                   {"has_dashboard": has_dashboard, "result": None, "description": DASHBOARD_DESCRIPTION})


def _run_dashboard(request: Request, store: Path):
    from living_evidence.tools.dashboard.build import build_dashboard
    return build_dashboard(str(store))


@router.post("/store/{slug}/dashboard")
def dashboard_run(request: Request, slug: str):
    store = _store_dir(request, slug)
    _ensure_idle(request, slug)
    result = _run_dashboard(request, store)
    return _render(request, slug, "dashboard", "stages/dashboard.html",
                   {"has_dashboard": True, "result": result, "description": DASHBOARD_DESCRIPTION,
                    "next_stage": {"message": "This is the end of the pipeline for this run. Open "
                                              "the dashboard above, or check the Overview page.",
                                   "links": [("Overview", f"/store/{slug}")]}})
