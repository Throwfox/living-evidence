"""The pipeline as the web app shows it.

The steps in order, what each paid step is estimated to cost before it runs,
how to run each one in the background (the same shared step functions the
command line uses), where each step stands for a project, and a plain sentence
for how a run ended.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from living_evidence.tools.state.ledger import PhaseStatus


@dataclass(frozen=True)
class Step:
    key: str
    title: str
    paid: bool
    restarts_on_rerun: bool
    description: str


STEPS: tuple[Step, ...] = (
    Step("protocol", "Protocol", False, False,
         "The question, criteria and search the project screens against."),
    Step("find", "Find & screen", True, True,
         "Search PubMed, screen each record against the protocol, and check citations."),
    Step("fulltext", "Full text", False, False,
         "Fetch open full text for accepted studies, or add a PDF."),
    Step("extract", "Extract", True, False,
         "Read each full text and record its findings."),
    Step("fidelity", "Fidelity", True, True,
         "Check each study's headline against its findings."),
    Step("code", "Code", True, False,
         "Code populations, drugs and outcomes against SNOMED CT, RxNorm and ATC."),
    Step("label", "Label", True, False,
         "Label each estimate's analysis type, adjustment and direction."),
    Step("synthesize", "Synthesize", False, False,
         "Group the findings into questions and pick one estimate per study."),
    Step("dashboard", "Dashboard", False, False,
         "The questions and their studies side by side."),
)
# Refresh is not one of the steps in order: it searches again for what is new
# since the last search, then the steps that follow are run from their pages.
REFRESH = Step("refresh", "Refresh", True, True,
               "Search for papers added since the last search and screen them; then bring "
               "the later steps up to date, each from its own page.")
STEP_BY_KEY = {step.key: step for step in (*STEPS, REFRESH)}

RESTART_NOTE = "Running it again starts over and pays again for the calls already made."
KEEP_NOTE = "Finished work is kept; running it again continues without paying again for it."


def settings_key(key: str) -> str:
    """Whose settings a step runs with: Refresh here only searches and screens."""
    return "find" if key == "refresh" else key


# ---- estimates ---------------------------------------------------------------------

def _remaining_budget(store: Path) -> float | None:
    from living_evidence.tools.cost.session import total_spent
    from living_evidence.tools.state.io import load_state, state_path
    if not state_path(store).exists():
        return None
    state = load_state(store)
    if state.budget_usd is None:
        return None
    return round(state.budget_usd - total_spent(state), 6)


def _studies(n: int) -> str:
    return f"{n} study" if n == 1 else f"{n} studies"


def _extract_detail(raw: dict) -> str:
    """The extract dry run in the page's words. Studies without full text are
    told apart below the estimate, so they are not repeated here."""
    would = len(raw.get("would_extract") or [])
    parts = [f"{_studies(would)} would be extracted ({raw.get('chunks_to_send', 0)} chunks)."
             if would else "No extraction calls would be made."]
    if raw.get("unpriced_models"):
        parts.append("No price is known for " + ", ".join(raw["unpriced_models"]) +
                     ', so the estimate leaves those calls out; add them under "pricing" in '
                     "config.json.")
    kept = int(raw.get("kept_outdated") or 0)
    if kept:
        parts.append(f"{_studies(kept)} extracted with an earlier version would be kept as "
                     f"{'it is' if kept == 1 else 'they are'}.")
    failing = len(raw.get("cannot_chunk") or [])
    if failing:
        parts.append(f"{_studies(failing)} could not be split into chunks and would fail.")
    return " ".join(parts)


def estimate(key: str, store: Path, cfg: dict, cfg_path: Path, **params: Any) -> dict | None:
    """What a paid step would cost, from its dry run; None for a free step.
    Calls no model. Find's estimate asks PubMed for a count (free)."""
    from living_evidence.tools.schema import steps
    store = Path(store)
    extra: dict[str, Any] = {}
    if key in ("find", "refresh"):
        raw = steps.find_estimate(store, cfg, query=params.get("query"),
                                  mindate=params.get("mindate"))
        expected, high, calls = raw["expected"], raw["high"], raw["calls"]
        records = int(raw["records"])
        extra = {"records": records, "too_many": records > steps.PUBMED_SEARCH_LIMIT}
        detail = (f"{records} records in PubMed for this search. PubMed returns at most "
                  f"{steps.PUBMED_SEARCH_LIMIT:,} records for one search, so narrow the search "
                  "(by date, for example) to screen them all."
                  if extra["too_many"] else
                  f"{records} records in PubMed for this search; a run screens every one. "
                  f"Screening costs about ${raw['per_record']:.4f} a record, less for records "
                  "set aside by design.")
    elif key == "extract":
        raw = steps.extract_step(store, cfg, dry_run=True)
        expected, high = raw["estimated_cost_usd"]["expected"], raw["estimated_cost_usd"]["high"]
        calls = sum(int(value or 0) for value in raw["planned_calls"].values())
        detail = _extract_detail(raw)
        missing = int(raw.get("no_local_fulltext") or 0)
        extra = {"missing_fulltext": missing,
                 "nothing_to_do": not raw.get("chunks_to_send") and not missing}
        if missing:
            # A run also looks for these online and extracts what it finds. What
            # that could add, if every one were found (chunks a study as recorded).
            from living_evidence.tools.cost.estimate import REFERENCE_CHUNK_CHARS, estimate_extraction
            from living_evidence.tools.cost.prices import price_table
            found = estimate_extraction([REFERENCE_CHUNK_CHARS] * round(3.4 * missing),
                                        raw.get("models") or {}, price_table(cfg))
            extra["if_all_found"] = {"expected": found["expected_usd"], "high": found["high_usd"]}
    elif key == "fidelity":
        raw = steps.fidelity_estimate(store, cfg)
        expected, high, calls = raw["expected"], raw["high"], raw["calls"]
        detail = f"One call for each of {raw['calls']} studies with findings."
    elif key in ("code", "label"):
        raw = (steps.code_step(store, cfg, cfg_path, dry_run=True) if key == "code"
               else steps.label_step(store, cfg, dry_run=True))
        expected, high = raw["estimated_cost_usd"]["expected"], raw["estimated_cost_usd"]["high"]
        calls = sum(int(value or 0) for value in raw["planned_calls"].values())
        todo = raw.get("to_code", raw.get("to_label"))
        detail = (f"{todo} {'labels' if key == 'code' else 'findings'} to send to the models; "
                  "saved answers are reused at no cost.")
    else:
        return None
    result = {"expected": expected, "high": high, "calls": calls, "detail": detail,
              "remaining_budget": _remaining_budget(store), "raw": raw,
              "missing_fulltext": 0, "nothing_to_do": False, "too_many": False,
              # Calls to these models are left out of the estimate, and stop a capped run.
              "unpriced_models": list(raw.get("unpriced_models") or [])}
    result.update(extra)
    return result


# ---- runs --------------------------------------------------------------------------

def runner(key: str, store: Path, cfg: dict, cfg_path: Path,
           **params: Any) -> Callable[[Any], Any]:
    """How to run a step in the background: a function of the run's control."""
    from living_evidence.tools.dashboard.build import build_dashboard
    from living_evidence.tools.schema import steps
    store = Path(store)

    def find(control):
        # Screen what the estimate counted; counted now when no number came with the run.
        retmax = params.get("retmax") or steps.records_to_screen(
            store, cfg, query=params.get("query"))
        return steps.find_step(store, cfg, cfg_path, query=params.get("query"),
                               retmax=max(1, min(int(retmax), steps.PUBMED_SEARCH_LIMIT)),
                               on_progress=control.on_progress)

    def refresh(control):
        from datetime import date
        from living_evidence.tools.state.io import load_state, save_state
        from living_evidence.tools.state.ledger import record_watermark
        # Every new record is screened, counted when the run starts, so none is
        # left behind once the search date moves on.
        count = steps.records_to_screen(store, cfg, query=params.get("query"),
                                        mindate=params.get("mindate"))
        result = steps.find_step(store, cfg, cfg_path, query=params.get("query"),
                                 retmax=max(1, count),
                                 mindate=params.get("mindate"), on_progress=control.on_progress)
        state = load_state(store)
        record_watermark(state, "pubmed", date.today().isoformat(),
                         now=date.today().isoformat())
        save_state(state, store)
        return result

    def synthesize(control):
        control.on_progress({"phase": "synthesize", "i": 0, "n": None, "detail": "grouping"})
        result = steps.synthesize_step(store, cfg, cfg_path)
        build_dashboard(store)
        return result

    runs: dict[str, Callable[[Any], Any]] = {
        "find": find,
        "fulltext": lambda control: steps.fulltext_step(store, cfg, on_progress=control.on_progress),
        "extract": lambda control: steps.extract_step(store, cfg, on_progress=control.on_progress),
        "fidelity": lambda control: steps.fidelity_step(store, cfg, on_progress=control.on_progress),
        "code": lambda control: steps.code_step(store, cfg, cfg_path,
                                                on_progress=control.on_progress),
        "label": lambda control: steps.label_step(store, cfg, on_progress=control.on_progress),
        "refresh": refresh,
        "synthesize": synthesize,
        "dashboard": lambda control: build_dashboard(store),
    }
    if key not in runs:
        raise KeyError(f"{key} does not run in the background")
    return runs[key]


def _cost(job) -> str:
    return f"Cost ${job.spent_usd:.2f}."


def _elapsed(job) -> str:
    seconds = int(job.elapsed())
    return f"{seconds // 60} min {seconds % 60} s" if seconds >= 60 else f"{seconds} s"


def summary(key: str, job) -> str:
    """One plain sentence (or two) for how a run ended."""
    step = STEP_BY_KEY.get(key)
    restarts = bool(step and step.restarts_on_rerun)
    paid = bool(step and step.paid)
    note = RESTART_NOTE if restarts else (KEEP_NOTE if paid else "")
    spent = f"Spent ${job.spent_usd:.2f}." if paid else ""

    def joined(*parts: str) -> str:
        return " ".join(part for part in parts if part)

    if job.stopped == "cancelled":
        return joined(f"Cancelled after {_elapsed(job)}.", spent, note)
    if job.stopped == "budget":
        reason = (job.error or "").rstrip(".")
        if "no price is known" in reason:     # not the budget: a model the cap cannot price
            return joined(f"Stopped: {reason}.", spent, note)
        return joined(f"Stopped at the project budget after spending ${job.spent_usd:.2f}. "
                      f"Raise the budget on the project page to "
                      f"{'run it again' if restarts else 'continue'}.", note)
    if job.error:
        return joined(f"Did not finish: {job.error.rstrip('.')}.", spent, note)
    r = job.result if isinstance(job.result, dict) else {}
    if key in ("find", "refresh"):
        return (f"Screened {r.get('total', 0)} records: {r.get('accepted', 0)} accepted, "
                f"{r.get('rejected', 0)} rejected, {r.get('queued', 0)} waiting for a "
                f"citation check. {_cost(job)}")
    if key == "fulltext":
        missing = len(r.get("needs_fulltext") or [])
        return (f"Full text found for {r.get('fulltext_verified', 0)} of "
                f"{r.get('studies_total', 0)} studies; {missing} still need it.")
    if key == "extract":
        return (f"Extracted {r.get('studies_extracted', 0)} studies: {r.get('claims', 0)} "
                f"findings. {_cost(job)}")
    if key == "fidelity":
        judged = sum(int(r.get(name, 0) or 0) for name in
                     ("supported", "overclaim", "unsupported", "caveat_omitted"))
        return (f"Checked {judged} studies: {r.get('supported', 0)} supported, "
                f"{r.get('overclaim', 0)} overclaimed, {r.get('unsupported', 0)} unsupported, "
                f"{r.get('unjudged', 0)} not judged. {_cost(job)}")
    if key == "code":
        return (f"{r.get('claims_fully_coded', 0)} of {r.get('claims', 0)} findings fully "
                f"coded; {len(r.get('labels_failed') or [])} labels failed. {_cost(job)}")
    if key == "label":
        return (f"Labelled {r.get('labelled', 0)} findings ({r.get('unchanged', 0)} were "
                f"already done); {len(r.get('failed') or [])} failed. {_cost(job)}")
    if key == "synthesize":
        counts = r.get("counts") or {}
        return (f"{counts.get('questions', 0)} questions, {counts.get('multi_study_questions', 0)}"
                f" with several studies, {counts.get('questions_with_two_ratios', 0)} with "
                "comparable ratios from several studies. The dashboard was rebuilt.")
    if key == "dashboard":
        return "The dashboard was rebuilt."
    return "Finished."


# ---- where each step stands ----------------------------------------------------------

def synthesis_current(store: Path) -> bool | None:
    """None without a synthesis; otherwise whether it matches its inputs."""
    import json
    from living_evidence.tools.dashboard.build import _synthesis_staleness
    path = Path(store) / "synthesis" / "synthesis.json"
    if not path.is_file():
        return None
    try:
        synthesis = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return _synthesis_staleness(Path(store), synthesis) is None


def _when(value: Any):
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _waiting_work(store: Path, state) -> dict[str, int]:
    """What each step still has to do, read from the store as the steps' own dry
    runs decide it (no network, no model): studies whose full text was never
    sought, studies to extract, studies with findings but no fidelity check,
    findings without current codes or labels."""
    import json
    from living_evidence.tools.claims.curation import active_claim_paths
    from living_evidence.tools.pipeline.extract_run import (
        extraction_decision, fulltext_extraction_pending, fulltext_source_expected)
    from living_evidence.tools.schema.mdio import read_node
    from living_evidence.tools.synthesis.codes import read_codes
    from living_evidence.tools.synthesis.label_run import label_is_current
    from living_evidence.tools.synthesis.labels import read_label
    from living_evidence.tools.synthesis.synthesize import _codes_match

    def read_json(path: Path) -> dict:
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}

    fulltext = store / "fulltext"
    sought_status = read_json(fulltext / "status.json")
    sought = set(sought_status.get("studies") or {})
    # Full text was last sought then: a study accepted later has not been looked for.
    times = [_when(sought_status.get("updated_at")),
             _when(state.phases["extract"].last_run) if "extract" in state.phases else None]
    since = max((t for t in times if t is not None), default=None)
    unsought = to_extract = 0
    for path in sorted((store / "studies").glob("s_*.json")):
        try:
            study = read_node(path)
        except (OSError, ValueError):
            continue
        if fulltext_source_expected(fulltext, study.study_id):
            should, _ = extraction_decision(
                study, has_fulltext=True,
                source_changed=fulltext_extraction_pending(fulltext, study.study_id))
            to_extract += bool(should)
        elif study.study_id not in sought:
            retrieved = _when(study.provenance.retrieved_at) if study.provenance else None
            if since is None or (retrieved is not None and retrieved > since):
                unsought += 1
    claims = []
    for path in active_claim_paths(store):
        try:
            claims.append(read_node(path))
        except (OSError, ValueError):
            continue
    judged = {item.get("study_id") for item in read_json(store / "fidelity" / "map.json")
              .get("studies") or [] if isinstance(item, dict)}
    uncoded = 0
    for claim in claims:
        codes = read_codes(store, claim.claim_id)
        uncoded += not (codes is not None and _codes_match(codes, claim))
    numeric = [c for c in claims if c.finding is not None and c.finding.value is not None]
    return {"unsought_fulltext": unsought, "to_extract": to_extract, "findings": len(claims),
            "unchecked_studies": len({c.study_id for c in claims} - judged),
            "uncoded": uncoded,
            "unlabelled": sum(not label_is_current(read_label(store, c.claim_id), c)
                              for c in numeric)}


def step_statuses(store: Path, state) -> dict[str, str]:
    """Every step's status: 'done', 'to run', 'out of date' or 'waiting' (an
    earlier step comes first). A step is to run while it has work waiting, so
    new papers from a refresh or a PDF upload show up in the steps they need."""
    store = Path(store)
    # An imported project can hold findings whose ledger never recorded the search.
    from living_evidence.tools.state.materialized import effective_phase
    found = bool(state) and effective_phase(state, store, "find").status == PhaseStatus.done
    extract = state.phases.get("extract") if state else None
    # A new project's extract phase starts "blocked" with no run; one that ran
    # with full-text errors is "blocked" with a run date, and did its work.
    extract_ran = bool(extract and (extract.status == PhaseStatus.done or (
        extract.status == PhaseStatus.blocked and extract.last_run)))
    work = _waiting_work(store, state) if found else {}
    findings = work.get("findings", 0)
    status = {"protocol": "done" if state and state.protocol else "to run",
              "find": "done" if found else ("to run" if state and state.protocol else "waiting")}
    if not found:
        status.update(fulltext="waiting", extract="waiting", fidelity="waiting", code="waiting",
                      label="waiting")
    else:
        sought = extract_ran or (store / "fulltext" / "status.json").is_file() or \
            "fulltext_verified" in (extract.counts if extract else {})
        status["fulltext"] = "to run" if work["unsought_fulltext"] or not sought else "done"
        status["extract"] = ("to run" if work["to_extract"] or not (extract_ran or findings)
                             else "done")
        for key, waiting in (("fidelity", "unchecked_studies"), ("code", "uncoded"),
                             ("label", "unlabelled")):
            status[key] = "waiting" if not findings else ("to run" if work[waiting] else "done")
    current = synthesis_current(store)
    if current is not None:
        status["synthesize"] = "done" if current else "out of date"
    else:
        ready = findings and status["code"] == "done" and status["label"] == "done"
        status["synthesize"] = "to run" if ready else "waiting"
    synthesis, page = store / "synthesis" / "synthesis.json", store / "dashboard.html"
    if not synthesis.is_file():
        status["dashboard"] = "waiting"
    elif not page.is_file() or page.stat().st_mtime < synthesis.stat().st_mtime:
        status["dashboard"] = "to run"
    else:
        status["dashboard"] = "done"
    return status


def step_status(key: str, store: Path, state) -> str:
    """One step's status (see step_statuses)."""
    return step_statuses(store, state).get(key, "waiting")


def next_step(store: Path, state, statuses: dict[str, str] | None = None) -> str | None:
    """The first step, in order, that is to run or out of date."""
    statuses = statuses if statuses is not None else step_statuses(store, state)
    for step in STEPS:
        if statuses.get(step.key) in ("to run", "out of date"):
            return step.key
    return None
