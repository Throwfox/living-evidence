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
    if key in ("find", "refresh"):
        raw = steps.find_estimate(store, cfg, query=params.get("query"),
                                  mindate=params.get("mindate"))
        expected, high, calls = raw["expected"], raw["high"], raw["calls"]
        detail = (f"{raw['records']} records in PubMed for this search; screening costs about "
                  f"${raw['per_record']:.4f} a record, less for records set aside by design.")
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
              "missing_fulltext": 0, "nothing_to_do": False}
    if key == "extract":
        result.update(extra)
    return result


# ---- runs --------------------------------------------------------------------------

def runner(key: str, store: Path, cfg: dict, cfg_path: Path,
           **params: Any) -> Callable[[Any], Any]:
    """How to run a step in the background: a function of the run's control."""
    from living_evidence.tools.dashboard.build import build_dashboard
    from living_evidence.tools.schema import steps
    store = Path(store)

    def refresh(control):
        from datetime import date
        from living_evidence.tools.state.io import load_state, save_state
        from living_evidence.tools.state.ledger import record_watermark
        result = steps.find_step(store, cfg, cfg_path, query=params.get("query"),
                                 retmax=int(params.get("retmax") or 100),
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
        "find": lambda control: steps.find_step(
            store, cfg, cfg_path, query=params.get("query"),
            retmax=int(params.get("retmax") or 100), mindate=params.get("mindate"),
            on_progress=control.on_progress),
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
    note = RESTART_NOTE if step and step.restarts_on_rerun else (
        KEEP_NOTE if step and step.paid else "")
    if job.stopped == "cancelled":
        return " ".join(part for part in (
            f"Cancelled after {_elapsed(job)}. Spent ${job.spent_usd:.2f}.", note) if part)
    if job.stopped == "budget":
        return " ".join(part for part in (
            f"Stopped at the project budget after spending ${job.spent_usd:.2f}. "
            "Raise the budget on the project page to continue.", note) if part)
    if job.error:
        return f"Did not finish: {job.error}"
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


def _done(state, phase: str) -> bool:
    entry = state.phases.get(phase) if state else None
    return bool(entry and entry.status == PhaseStatus.done)


def _has_files(store: Path, folder: str) -> bool:
    return any((store / folder).glob("c_*.json"))


def step_status(key: str, store: Path, state) -> str:
    """'done', 'to run', 'out of date' or 'waiting' (an earlier step comes first)."""
    store = Path(store)
    found, extracted = _done(state, "find"), _done(state, "extract")
    if key == "protocol":
        return "done" if state and state.protocol else "to run"
    if key == "find":
        return "done" if found else ("to run" if state and state.protocol else "waiting")
    if key == "fulltext":
        tried = extracted or "fulltext_verified" in (
            state.phases["extract"].counts if state and "extract" in state.phases else {})
        return "done" if tried else ("to run" if found else "waiting")
    if key == "extract":
        return "done" if extracted else ("to run" if found else "waiting")
    if key == "fidelity":
        return "done" if _done(state, "fidelity") else ("to run" if extracted else "waiting")
    if key in ("code", "label"):
        folder = "standard_codes" if key == "code" else "estimate_labels"
        return "done" if _has_files(store, folder) else ("to run" if extracted else "waiting")
    if key == "synthesize":
        current = synthesis_current(store)
        if current is not None:
            return "done" if current else "out of date"
        ready = _has_files(store, "standard_codes") and _has_files(store, "estimate_labels")
        return "to run" if ready else "waiting"
    if key == "dashboard":
        synthesis, page = store / "synthesis" / "synthesis.json", store / "dashboard.html"
        if not synthesis.is_file():
            return "waiting"
        if not page.is_file() or page.stat().st_mtime < synthesis.stat().st_mtime:
            return "to run"
        return "done"
    return "waiting"


def next_step(store: Path, state) -> str | None:
    """The first step, in order, that is to run or out of date."""
    for step in STEPS:
        if step_status(step.key, store, state) in ("to run", "out of date"):
            return step.key
    return None
