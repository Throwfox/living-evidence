"""The synthesis steps, shared by the command line and the web app.

the steps after extraction are run the same way from both: the command
handlers in `cli.py` and the web app's step pages call these functions, so
neither re-implements them. Errors that stop a step before it starts (no
vocabulary index, no model key, a profile that cannot be read) are raised as
`StepError` with a message for the person running it.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from living_evidence.tools.model_servers import (
    ModelAccess, ModelServerError, key_needed, model_access)
from living_evidence.tools.parallel import workers_in


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class StepError(Exception):
    """A synthesis step cannot start: no vocabulary index, no model key, or no profile."""


DEFAULT_PROFILE = "diabetes-drugs-cancer"


def _access(cfg: dict, what: str, models) -> ModelAccess:
    """What a step's model calls need; StepError when it is not all there."""
    models = list(models)
    try:
        access = model_access(cfg, models)
    except ModelServerError as exc:
        raise StepError(str(exc)) from exc
    if access is None:
        raise StepError(key_needed(cfg, what, models))
    return access


def _profile_name(state, cfg: dict, explicit: str | None) -> str:
    return (explicit or (state.synthesis_profile if state else None)
            or (cfg.get("synthesis") or {}).get("profile") or DEFAULT_PROFILE)


def profile_name(store, cfg: dict, explicit: str | None = None) -> str:
    """Which grouping profile a run would use (see profile_for)."""
    return _profile_name(_state_of(store) if store is not None else None, cfg, explicit)


def profile_for(store, cfg: dict, explicit: str | None, *, remember: bool):
    """The project's grouping profile: the one named now, else the one this
    project used before, else config `synthesis.profile`, else the shipped
    default. One named now is remembered for the project when `remember`."""
    from living_evidence.tools.state.io import load_state, save_state, state_path
    from living_evidence.tools.synthesis.profile import load_profile
    state = load_state(store) if state_path(store).exists() else None
    if explicit and Path(explicit).suffix:
        explicit = str(Path(explicit).resolve())     # a path keeps working from any folder
    name = _profile_name(state, cfg, explicit)
    try:
        profile = load_profile(name)
    except (OSError, ValueError) as exc:
        raise StepError(f"cannot read grouping profile {name}: {exc}") from exc
    if remember and explicit and state is not None and state.synthesis_profile != explicit:
        state.synthesis_profile = explicit
        save_state(state, store)
    return profile


def synthesis_models(cfg: dict, step: str) -> dict[str, str]:
    conf = (cfg.get("synthesis") or {}).get(step) or {}
    return {"model_a": conf.get("model_a", "openai/gpt-6-luna"),
            "model_b": conf.get("model_b", "anthropic/claude-haiku-5.5"),
            "judge_model": conf.get("judge_model", "openai/gpt-6.1-terra")}


def open_vocabulary(cfg: dict, cfg_path):
    from living_evidence.tools.synthesis.athena import VocabularyMissing, open_index
    try:
        return open_index(cfg, cfg_path)
    except (OSError, ValueError, VocabularyMissing) as exc:
        raise StepError(str(exc)) from exc


def coding_topic(store) -> str | None:
    """What the models are told the project is about when they code a term."""
    protocol = getattr(_state_of(store), "protocol", None)
    return (protocol.research_question or protocol.scope_string) if protocol is not None else None


def citation_gate(cfg: dict, cfg_path):
    """The citation check, ready to use; StepError when it cannot start."""
    from living_evidence.tools.digest import gate as gate_module
    setup = gate_module.resolve_gate(cfg, Path(cfg_path))
    try:
        gate_module.preflight_gate(setup)
    except gate_module.GateUnreachable as exc:
        raise StepError(f"the citation check cannot start: {exc}") from exc
    return gate_module.SubprocessGate(setup.cmd, env=setup.env)


def code_step(store, cfg: dict, cfg_path, *, profile_name: str | None = None,
              workers: int | None = None, dry_run: bool = False, on_progress=None) -> dict:
    """Standardize terms (`code`), shared by the command and by refresh. `workers`
    comes before the setting."""
    from living_evidence.agent.concept_coder import ConceptCoder
    from living_evidence.agent.json_chat import JsonChat
    from living_evidence.tools.cost.prices import price_table
    from living_evidence.tools.state.io import load_state, save_state, state_path
    from living_evidence.tools.state.ledger import PhaseState, PhaseStatus
    from living_evidence.tools.synthesis.code_run import plan_codes, run_codes
    index = open_vocabulary(cfg, cfg_path)
    profile = profile_for(store, cfg, profile_name, remember=not dry_run)
    models = synthesis_models(cfg, "code")
    access = "dry-run" if dry_run else _access(cfg, "standardizing terms", models.values())
    state = load_state(store) if state_path(store).exists() else None
    topic = coding_topic(store)
    chat = JsonChat(access, cache_path=(
        Path(store) / "_audit" / "model-cache" / "standard-codes.jsonl"))
    coder = ConceptCoder(chat, index, topic=topic, **models)
    if dry_run:
        plan = plan_codes(store, coder, profile, index, prices=price_table(cfg))
        return {**plan, "models": models, "vocabulary_release": index.release()}
    result = run_codes(store, coder, profile, index,
                       vocabulary_release=index.release(), workers=workers or workers_in(cfg, "code"),
                       on_progress=on_progress)
    if state is not None:
        state = load_state(store)
        # Coding takes the place of the older normalize stage in the ledger.
        state.phases["normalize"] = PhaseState(
            status=PhaseStatus.done, last_run=_now(),
            counts={"claims": result["claims"],
                    "claims_fully_coded": result["claims_fully_coded"],
                    "distinct_labels": result["distinct_labels"],
                    "labels_failed": len(result["labels_failed"])})
        state.updated = _now()
        save_state(state, store)
    return {**result, "profile": profile.name, "vocabulary_release": index.release()}


def label_step(store, cfg: dict, *, workers: int | None = None, dry_run: bool = False,
               on_progress=None) -> dict:
    """Classify estimates (`label`), shared by the command and by refresh. `workers`
    comes before the setting."""
    from living_evidence.agent.estimate_labeler import EstimateLabeler, StudyDesignLabeler
    from living_evidence.agent.json_chat import JsonChat
    from living_evidence.tools.cost.prices import price_table
    from living_evidence.tools.synthesis.label_run import plan_labels, run_labels
    models = synthesis_models(cfg, "label")
    access = "dry-run" if dry_run else _access(cfg, "classifying estimates", models.values())
    # Answers are cached in the store, so a rerun pays only for new findings.
    chat = JsonChat(access, cache_path=(
        Path(store) / "_audit" / "model-cache" / "estimate-labels.jsonl"))
    labeler = EstimateLabeler(chat, **models)
    if dry_run:
        return {**plan_labels(store, labeler, prices=price_table(cfg)), "models": models}
    return run_labels(store, labeler, workers=workers or workers_in(cfg, "label"), on_progress=on_progress,
                      study_labeler=StudyDesignLabeler(chat, models["model_a"], models["model_b"]))


def synthesize_step(store, cfg: dict, cfg_path, *, profile_name: str | None = None) -> dict:
    """Group by question (`synthesize`), shared by the command and by refresh. No model."""
    from living_evidence.tools.state.io import load_state, save_state, state_path
    from living_evidence.tools.state.ledger import PhaseState, PhaseStatus
    from living_evidence.tools.synthesis.synthesize import (
        SYNTHESIS_FILE, NothingCoded, run_synthesis)
    index = open_vocabulary(cfg, cfg_path)
    profile = profile_for(store, cfg, profile_name, remember=True)
    try:
        result = run_synthesis(store, profile, index, vocabulary_release=index.release())
    except NothingCoded as exc:
        raise StepError(str(exc)) from exc
    counts = result["counts"]
    if state_path(store).exists():
        state = load_state(store)
        # Synthesis takes the place of the older roll-up in the ledger.
        state.phases["aggregate"] = PhaseState(
            status=PhaseStatus.done, last_run=_now(),
            counts={"questions": counts["questions"],
                    "multi_study_questions": counts["multi_study_questions"],
                    "findings": counts["findings"], "in_questions": counts["in_questions"]})
        state.updated = _now()
        save_state(state, store)
    return {"counts": counts, "path": str(Path(store) / SYNTHESIS_FILE),
            "profile": profile.name, "vocabulary_release": index.release(),
            "profile_concepts_missing_from_vocabulary": profile.unresolved(index)}


def create_dashboard_checkpoint(store) -> int:
    """Snapshot a store after its synthesis as a "dashboard" checkpoint, ready
    for checkpoint-export. Returns the checkpoint's version."""
    from living_evidence.tools.schema.cli import checkpoint_after
    from living_evidence.tools.state.io import load_state, state_path
    store = Path(store)
    if not state_path(store).exists():
        raise StepError(f"no state.json in {store}; run `init` first")
    synthesis_file = store / "synthesis" / "synthesis.json"
    if not synthesis_file.is_file():
        raise StepError("no question groups in this store: run `group-by-question` "
                        "(and `dashboard`) before a dashboard checkpoint")
    if not (store / "dashboard.html").is_file():
        from living_evidence.tools.dashboard.build import build_dashboard
        build_dashboard(store)
    counts = json.loads(synthesis_file.read_text(encoding="utf-8")).get("counts") or {}
    state = load_state(store)
    return checkpoint_after(
        state, store, "dashboard", config={"profile": state.synthesis_profile},
        counts={key: counts.get(key) for key in (
            "findings", "studies", "questions", "multi_study_questions",
            "questions_with_two_ratios")},
        now=_now())


# --- find, full text, extract and fidelity ----------------------------------------
# The same work `refresh` does for these stages, with the defaults the command
# line uses. The `find`, `extract` and `fidelity` commands keep their own
# handlers, which take more options.

_JUDGE_DEFAULTS = {"reviewer_a_model": "anthropic/claude-haiku-4.5",
                   "reviewer_b_model": "google/gemini-3-flash-preview",
                   "tiebreaker_model": "anthropic/claude-sonnet-4.6"}
_EXTRACT_DEFAULTS = {"extractor_a_model": "anthropic/claude-haiku-4.5",
                     "extractor_b_model": "google/gemini-3-flash-preview",
                     "judge_model": "anthropic/claude-sonnet-4.6"}
FIDELITY_DEFAULT_MODEL = "anthropic/claude-sonnet-4.6"
REFINE_DEFAULT_MODEL = "anthropic/claude-sonnet-4.6"
DRAFT_DEFAULT_MODEL = "anthropic/claude-sonnet-4.6"


def _state_of(store):
    from living_evidence.tools.state.io import load_state, state_path
    return load_state(store) if state_path(store).exists() else None


def screening_models(cfg: dict) -> dict[str, str]:
    rj = cfg.get("relevance_judge") or {}
    return {"reviewer_a": rj.get("reviewer_a_model", _JUDGE_DEFAULTS["reviewer_a_model"]),
            "reviewer_b": rj.get("reviewer_b_model", _JUDGE_DEFAULTS["reviewer_b_model"]),
            "tiebreaker": rj.get("tiebreaker_model", _JUDGE_DEFAULTS["tiebreaker_model"])}


def screening_in_use(cfg: dict) -> list[str]:
    """The models a search is screened with: the tiebreaker can be off."""
    models = screening_models(cfg)
    tiebreaker = (cfg.get("relevance_judge") or {}).get("tiebreaker_enabled", True)
    return [models["reviewer_a"], models["reviewer_b"], *([models["tiebreaker"]] if tiebreaker else [])]


def build_screener(cfg: dict):
    """The screening judge, or None when its models cannot be called: nothing is
    screened out then."""
    access = model_access(cfg, screening_in_use(cfg))
    if access is None:
        return None
    from living_evidence.agent.dual_reviewer_judge import DualReviewerRelevanceJudge
    models = screening_models(cfg)
    return DualReviewerRelevanceJudge(
        api_key=access, reviewer_a_model=models["reviewer_a"],
        reviewer_b_model=models["reviewer_b"], tiebreaker_model=models["tiebreaker"],
        tiebreaker_enabled=(cfg.get("relevance_judge") or {}).get("tiebreaker_enabled", True))


# Projects descended from the 2026-10-01 regression run carry the name of a fixed
# set of papers where their search should be. The search itself travels in a file.
SAVED_SEARCH_FILE = "executed-query-reference-only.txt"
COHORT_LABEL_PREFIX = "paired-regression-"


def is_cohort_label(query: str | None) -> bool:
    return bool(query) and query.strip().startswith(COHORT_LABEL_PREFIX)


def _saved_search(store) -> str | None:
    try:
        return (Path(store) / SAVED_SEARCH_FILE).read_text(encoding="utf-8").strip() or None
    except (OSError, ValueError):
        return None


def project_query(store, state) -> str | None:
    """The search written for this project: the ledger's, or the one in its saved
    file when the ledger holds only a cohort label. None when neither is a search."""
    query = state.query if state else None
    return _saved_search(store) if is_cohort_label(query) else (query or None)


def search_on_record(store) -> dict:
    """The search a new Find or a Refresh starts from, and where it comes from:
    the last PubMed search run in this project ("last_run", with its date), else
    the query the project was created with ("project"), else the protocol's scope
    ("protocol"). A run that fetched a fixed list of PMIDs is not a search, and a
    cohort label is not a query: the project's saved search file stands in for it
    ("saved_file"), or there is no search ("not_recorded")."""
    store = Path(store)
    for run in sorted((store / "_audit" / "runs").glob("find-*"), reverse=True):
        try:
            ledger = json.loads((run / "retrieval-ledger.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        query = ledger.get("query") if isinstance(ledger, dict) else None
        if (ledger.get("mode") == "fixed_pmids" or not isinstance(query, str) or not query.strip()
                or is_cohort_label(query)):
            continue
        try:
            started = json.loads((run / "manifest.json").read_text(encoding="utf-8"))["started_at"]
        except (OSError, ValueError, KeyError, TypeError):
            started = None
        return {"query": query.strip(), "source": "last_run",
                "date": started[:10] if isinstance(started, str) else None}
    state = _state_of(store)
    if state is not None and is_cohort_label(state.query):
        saved = project_query(store, state)
        return {"query": saved, "source": "saved_file" if saved else "not_recorded", "date": None}
    if state is not None and state.query:
        return {"query": state.query, "source": "project", "date": None}
    protocol = state.protocol if state else None
    return {"query": protocol.scope_string if protocol else None, "source": "protocol", "date": None}


def _search_query(store, query: str | None) -> str:
    record = search_on_record(store) if not query else {"query": query, "source": "given"}
    chosen = record["query"]
    if is_cohort_label(chosen):
        raise StepError(f"{chosen!r} names a fixed set of papers; it is not a PubMed search")
    if record["source"] == "not_recorded":
        raise StepError("the original search is not on record in this project: write a PubMed "
                        "search first")
    if not chosen:
        raise StepError("no search query: set the protocol first")
    return chosen


PUBMED_SEARCH_LIMIT = 10_000      # PubMed returns at most this many records for one search


def records_to_screen(store, cfg: dict, *, query: str | None = None,
                      mindate: str | None = None) -> int:
    """How many records a run of this search screens: every record PubMed has
    for it, counted now (free). Refuses a search PubMed cannot return whole."""
    from living_evidence.tools.sources import pubmed
    count = pubmed.count_pubmed(_search_query(store, query), api_key=cfg.get("ncbi_api_key"),
                                mindate=mindate)
    if count > PUBMED_SEARCH_LIMIT:
        raise StepError(
            f"PubMed has {count:,} records for this search and returns at most "
            f"{PUBMED_SEARCH_LIMIT:,} for one search; narrow the search (by date, for example) "
            "to screen them all. Nothing was searched or screened.")
    return count


def note_unscreened(result: dict, audit: dict, retmax: int) -> dict:
    """Add to a find result how many records PubMed has for the search and how
    many `retmax` left out, and say so on stderr when there are any."""
    found = audit.get("records_found")
    if found is None:
        return result
    left = max(0, found - retmax)
    if left:
        print(f"warning: {left} of {found} records were not screened (--retmax {retmax}). "
              "Run again without --retmax to screen them all.", file=sys.stderr)
    return {**result, "records_found": found, "unscreened": left}


def find_estimate(store, cfg: dict, *, query: str | None = None,
                  mindate: str | None = None, retmax: int | None = None) -> dict:
    """The free PubMed count for the search and the cost of screening it, at most.
    `retmax`, if given, is the most records a run would screen."""
    from living_evidence.tools.cost.estimate import estimate_screening
    from living_evidence.tools.cost.prices import price_table
    from living_evidence.tools.sources import pubmed
    chosen = _search_query(store, query)
    found = pubmed.count_pubmed(chosen, api_key=cfg.get("ncbi_api_key"), mindate=mindate)
    records = found if retmax is None else min(found, retmax)
    return {**estimate_screening(records, screening_models(cfg), price_table(cfg)),
            "query": chosen, "mindate": mindate,
            "records_found": found, "unscreened": found - records}


def find_step(store, cfg: dict, cfg_path, *, query: str | None = None, retmax: int = 100,
              mindate: str | None = None, on_progress=None) -> dict:
    """Search PubMed, screen the records and check citations, as `refresh` does.
    The query used is kept as the project's query."""
    from living_evidence.tools.digest import gate as gate_module
    from living_evidence.tools.find.relevance import ScreeningProtocol
    from living_evidence.tools.pipeline import find_digest
    from living_evidence.tools.schema.cli import checkpoint_after
    from living_evidence.tools.sources import clinicaltrials, pubmed
    from living_evidence.tools.sources.design import resolve_excluded_tiers, resolve_focus_name
    from living_evidence.tools.state.io import load_state, save_state
    from living_evidence.tools.state.ledger import record_run
    store = Path(store)
    state = _state_of(store)
    if state is None or state.protocol is None:
        raise StepError("no protocol: set the question and criteria first")
    chosen = _search_query(store, query)
    setup = gate_module.resolve_gate(cfg, Path(cfg_path))
    try:
        gate_module.preflight_gate(setup)
    except gate_module.GateUnreachable as exc:
        raise StepError(f"citation gate cannot start: {exc}. Nothing was searched or "
                        "screened.") from exc
    try:
        judge = build_screener(cfg)
    except ModelServerError as exc:
        raise StepError(f"{exc}. Nothing was searched or screened.") from exc
    p = state.protocol
    scope = ScreeningProtocol(
        research_question=p.research_question, population=p.picos.population,
        intervention=p.picos.intervention, comparator=p.picos.comparator,
        outcome=p.picos.outcome, study_design=p.picos.study_design,
        inclusion=list(p.inclusion), exclusion=list(p.exclusion), scope_string=p.scope_string)
    ds = cfg.get("design_screen", {})
    explicit = set(ds["excluded_tiers"]) if "excluded_tiers" in ds else None
    excluded = resolve_excluded_tiers(ds.get("focus"), explicit)
    fetch_trials = resolve_focus_name(ds.get("focus"), explicit) != "rwd"
    if on_progress:
        on_progress({"phase": "find", "i": 0, "n": None, "detail": "searching PubMed"})
    audit: dict = {}
    records = pubmed.search_pubmed(chosen, retmax=retmax, api_key=cfg.get("ncbi_api_key"),
                                   mindate=mindate, audit=audit)
    trials = clinicaltrials.search_clinicaltrials(chosen, page_size=retmax) if fetch_trials else []
    if on_progress:
        on_progress({"phase": "find", "i": 0, "n": len(records),
                     "detail": f"screening {len(records)} records"})
    rf = cfg.get("review_flag", {})
    result = find_digest.run_find_digest(
        records, trials, gate=gate_module.SubprocessGate(setup.cmd, env=setup.env),
        store_dir=str(store), judge=judge, query=chosen, scope=scope, excluded_tiers=excluded,
        review_min_confidence=rf.get("min_confidence", find_digest.DEFAULT_REVIEW_MIN_CONFIDENCE),
        retrieval_audit=audit, on_progress=on_progress, workers=workers_in(cfg, "find"))
    result = note_unscreened(result, audit, retmax)
    state = load_state(store)
    state.query = chosen
    record_run(state, result, now=_now())
    save_state(state, store)
    checkpoint_after(state, store, "find",
                     config={"retmax": retmax, "focus": ds.get("focus"), "mindate": mindate,
                             "relevance_judge": cfg.get("relevance_judge") if judge else None},
                     counts=result, now=_now())
    return result


def fulltext_step(store, cfg: dict, *, on_progress=None) -> dict:
    """Look for open full text for accepted studies (no model call)."""
    from living_evidence.tools.pipeline.extract_run import run_acquire_fulltext
    from living_evidence.tools.sources import doi_oa, pmc_cloud, pubmed
    from living_evidence.tools.state.io import load_state, save_state, state_path
    from living_evidence.tools.state.ledger import record_fulltext_acquisition
    if on_progress:
        on_progress({"phase": "fulltext", "i": 0, "n": None, "detail": "looking for full text"})
    result = run_acquire_fulltext(
        store, fetch=pubmed._default_fetch, api_key=cfg.get("ncbi_api_key"),
        oa_fetch=doi_oa._default_fetch, openalex_fetch=doi_oa._default_fetch,
        pmc_cloud_fetch=pmc_cloud._default_fetch, unpaywall_email=cfg.get("unpaywall_email"),
        **({"on_progress": on_progress} if on_progress else {}))
    if state_path(store).exists():
        state = load_state(store)
        record_fulltext_acquisition(state, result, now=_now())
        save_state(state, store)
    return result


def extraction_models(cfg: dict) -> tuple[dict[str, str], bool]:
    ex, vf = cfg.get("extract", {}), cfg.get("verify", {})
    models = {"extractor_a": ex.get("extractor_a_model", _EXTRACT_DEFAULTS["extractor_a_model"]),
              "extractor_b": ex.get("extractor_b_model", _EXTRACT_DEFAULTS["extractor_b_model"]),
              "judge": ex.get("judge_model", _EXTRACT_DEFAULTS["judge_model"])}
    if ex.get("study_context", True) is not False:
        models["study_context"] = ex.get("study_context_model", models["extractor_a"])
    models.update({"verifier_a": vf.get("verifier_a_model", models["extractor_a"]),
                   "verifier_b": vf.get("verifier_b_model", models["extractor_b"]),
                   "verify_judge": vf.get("judge_model", models["judge"])})
    return models, vf.get("enabled") is not False


def extraction_in_use(cfg: dict) -> list[str]:
    """The models an extraction calls: verification can be off."""
    models, verify = extraction_models(cfg)
    checking = ("verifier_a", "verifier_b", "verify_judge")
    return [model for role, model in models.items() if verify or role not in checking]


def extraction_access(cfg: dict) -> ModelAccess:
    return _access(cfg, "extraction", extraction_in_use(cfg))


def build_verifier(access: ModelAccess, models: dict[str, str]):
    from living_evidence.agent.dual_verifier import DualVerifier
    return DualVerifier(api_key=access, verifier_a_model=models["verifier_a"],
                        verifier_b_model=models["verifier_b"], judge_model=models["verify_judge"])


def build_extractor(cfg: dict, api_key: str | ModelAccess, models: dict[str, str]):
    from living_evidence.agent.dual_extractor import DualExtractorReconciler
    ex = cfg.get("extract", {})
    chunking = ex.get("chunking", {})
    return DualExtractorReconciler(
        api_key=api_key, a_model=models["extractor_a"], b_model=models["extractor_b"],
        judge_model=models["judge"], max_chunk_chars=int(chunking.get("max_chars", 12000)),
        overlap_chars=int(chunking.get("overlap_chars", 1200)),
        max_chunks=int(chunking.get("max_chunks", 64)),
        max_attempts=int(ex.get("max_attempts", 2)),
        study_context="study_context" in models,
        context_model=models.get("study_context"),
        judge_mode=ex.get("judge_mode", "decisions"))


def extract_step(store, cfg: dict, *, dry_run: bool = False, force_extract: bool = False,
                 on_progress=None, look_online: bool = True,
                 study_ids: list[str] | None = None) -> dict:
    """Extract findings from studies with full text. `dry_run` returns the plan
    and estimate the `extract --dry-run` command prints, calling no model. With
    `look_online` False the run reads only full text already in the store, so it
    extracts exactly what the dry run priced. With `study_ids` only those studies
    are read, in full, from the stored text. Each study extracted is then checked against
    its abstract."""
    from living_evidence.tools.cost.prices import price_table
    from living_evidence.tools.pipeline.extract_plan import plan_extract, with_estimate
    from living_evidence.tools.pipeline.extract_run import run_extract
    from living_evidence.tools.schema.cli import checkpoint_after
    from living_evidence.tools.sources import doi_oa, pmc_cloud, pubmed
    from living_evidence.tools.state.io import load_state, save_state
    from living_evidence.tools.state.ledger import record_extract
    access = "dry-run" if dry_run else extraction_access(cfg)
    models, verify_enabled = extraction_models(cfg)
    extractor = build_extractor(cfg, access, models)
    state = _state_of(store)
    scope = state.protocol.scope_string if state and state.protocol else None
    if dry_run:
        plan = plan_extract(store, extractor, scope=scope, study_ids=study_ids,
                            numeric_claims_only=cfg.get("extract", {}).get("numeric_claims_only") is True)
        return with_estimate(plan, models, price_table(cfg), verify=verify_enabled,
                             check_model=fidelity_model(cfg))
    verifier = build_verifier(access, models) if verify_enabled else None
    result = run_extract(store, extractor, scope=scope, fetch=pubmed._default_fetch,
                         api_key=cfg.get("ncbi_api_key"), verifier=verifier,
                         openalex_fetch=doi_oa._default_fetch,
                         pmc_cloud_fetch=pmc_cloud._default_fetch,
                         unpaywall_email=cfg.get("unpaywall_email"),
                         force_extract=force_extract, on_progress=on_progress,
                         look_online=look_online and not study_ids, study_ids=study_ids,
                         workers=workers_in(cfg, "extract"), checker=abstract_checker(cfg),
                         numeric_claims_only=cfg.get("extract", {}).get("numeric_claims_only") is True)
    state = load_state(store)
    record_extract(state, result, now=_now(), one_study=bool(study_ids))
    save_state(state, store)
    checkpoint_after(state, store, "extract",
                     config={"extractor_a_model": models["extractor_a"],
                             "extractor_b_model": models["extractor_b"],
                             "judge_model": models["judge"], "verify_enabled": verify_enabled},
                     counts=result, now=_now())
    return result


def abstract_checker(cfg: dict):
    """What settles the numbers code cannot, for the check of each study that Extract makes.
    When its model cannot be called those numbers wait, and the extraction goes on."""
    from living_evidence.agent.openrouter_fidelity import OpenRouterFidelityJudge
    from living_evidence.tools.fidelity.judge import FakeFidelityJudge
    model = fidelity_model(cfg)
    access = model_access(cfg, [model])
    return OpenRouterFidelityJudge(access, model) if access else FakeFidelityJudge()


def fidelity_model(cfg: dict) -> str:
    return (cfg.get("fidelity_judge") or {}).get("model") or FIDELITY_DEFAULT_MODEL


def refine_model(cfg: dict) -> str:
    """The model that helps refine the research question."""
    models = cfg.get("models") or {}
    return models.get("intent") or models.get("classify") or REFINE_DEFAULT_MODEL


def draft_model(cfg: dict) -> str:
    """The model that drafts the search and the criteria on the Protocol page."""
    return (cfg.get("protocol_draft") or {}).get("model", DRAFT_DEFAULT_MODEL)


def models_in_use(cfg: dict) -> dict[str, list[str]]:
    """Every model the pages and the default steps call, by what it is used for."""
    return {"question refinement": [refine_model(cfg)], "protocol drafting": [draft_model(cfg)],
            "screening": screening_in_use(cfg), "extraction": extraction_in_use(cfg),
            "the check against the abstracts": [fidelity_model(cfg)],
            "standardizing terms": list(synthesis_models(cfg, "code").values()),
            "classifying estimates": list(synthesis_models(cfg, "label").values())}


def fidelity_estimate(store, cfg: dict, *, study_ids: list[str] | None = None) -> dict:
    """What the completeness check would cost for every study, or only `study_ids`. Most
    studies are compared without a model: `asked` is how many need a call."""
    from living_evidence.agent.openrouter_fidelity import prompt_chars
    from living_evidence.tools.cost.estimate import estimate_fidelity
    from living_evidence.tools.cost.prices import price_table
    from living_evidence.tools.fidelity.run import _claim_brief, studies_to_ask
    plan = studies_to_ask(store, study_ids=study_ids)
    chars = sum(prompt_chars(study.title or "", study.body or "", numbers, [_claim_brief(c) for c in claims])
                for study, claims, numbers in plan["ask"])
    return {"studies": plan["studies"], "asked": len(plan["ask"]), **estimate_fidelity(
        len(plan["ask"]), fidelity_model(cfg), price_table(cfg), prompt_chars=chars,
        numbers=sum(len(numbers) for *_, numbers in plan["ask"]))}


def fidelity_step(store, cfg: dict, *, on_progress=None, study_ids: list[str] | None = None) -> dict:
    """The completeness check (`fidelity`) of studies already extracted: the numbers of each
    abstract against its findings. Extract makes it for every study it reads.
    With `study_ids` only those are checked again; no checkpoint is made then (a
    checkpoint copies the whole project). No model is needed when code settles all numbers."""
    from living_evidence.agent.openrouter_fidelity import OpenRouterFidelityJudge
    from living_evidence.tools.fidelity.judge import FakeFidelityJudge
    from living_evidence.tools.fidelity.run import run_fidelity, studies_to_ask
    from living_evidence.tools.schema.cli import checkpoint_after
    from living_evidence.tools.state.io import load_state, save_state
    from living_evidence.tools.state.ledger import record_fidelity
    model = fidelity_model(cfg)
    judge = (OpenRouterFidelityJudge(_access(cfg, "the check against the abstracts", [model]), model)
             if studies_to_ask(store, study_ids=study_ids)["ask"] else FakeFidelityJudge())
    result = run_fidelity(store, judge, now=_now(),
                          on_progress=on_progress, study_ids=study_ids,
                          workers=workers_in(cfg, "fidelity"))
    state = load_state(store)
    record_fidelity(state, result, now=_now())
    save_state(state, store)
    if study_ids is None:
        checkpoint_after(state, store, "fidelity", config={"model": model}, counts=result, now=_now())
    return result
