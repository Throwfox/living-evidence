"""The pipeline as the web app shows it.

The steps in order, what each paid step is estimated to cost before it runs,
how to run each one in the background (the same shared step functions the
command line uses), where each step stands for a project, and a plain sentence
for how a run ended.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from living_evidence.tools.state.step_status import (  # noqa: F401  (used by the pages)
    next_step, step_status, step_statuses, synthesis_current,
)
from living_evidence.tools.step_names import CHECK as CHECK_NAME, NAMES
from living_evidence.webapp.answers import answer, file_signature


@dataclass(frozen=True)
class Step:
    key: str
    title: str
    paid: bool
    restarts_on_rerun: bool
    description: str


def _renamed(key: str, *, paid: bool, restarts_on_rerun: bool) -> Step:
    name = NAMES[key]
    return Step(key, name.title, paid, restarts_on_rerun, name.description)


STEPS: tuple[Step, ...] = (
    Step("protocol", "Protocol", False, False,
         "The question, criteria and search the project screens against."),
    Step("find", "Find & screen", True, True,
         "Search PubMed, screen each record against the protocol, and check citations."),
    Step("fulltext", "Full text", False, False,
         "Fetch open full text for accepted studies, or add a PDF."),
    Step("extract", "Extract", True, False,
         "Read each full text, record its findings and check them against the abstract."),
    _renamed("code", paid=True, restarts_on_rerun=False),
    _renamed("label", paid=True, restarts_on_rerun=False),
    _renamed("synthesize", paid=False, restarts_on_rerun=False),
    Step("dashboard", "Dashboard", False, False,
         "The questions and their studies side by side."),
)
# Refresh is not one of the steps in order: it searches again for what is new
# since the last search, then the steps that follow are run from their pages.
REFRESH = Step("refresh", "Refresh", True, True,
               "Search for papers added since the last search and screen them; then bring "
               "the later steps up to date, each from its own page.")
STEP_BY_KEY = {step.key: step for step in (*STEPS, REFRESH)}
# Not a step: a button on the Extract page, for studies already extracted.
CHECK = Step("fidelity", CHECK_NAME.title, True, False, CHECK_NAME.description)
_RUNS = {**STEP_BY_KEY, CHECK.key: CHECK}


def page_of(key: str) -> str:
    """The step whose page shows a run."""
    return "extract" if key == CHECK.key else key

RESTART_NOTE = "Running it again starts over and pays again for the calls already made."
KEEP_NOTE = "Finished work is kept; running it again continues without paying again for it."


def settings_key(key: str) -> str:
    """Whose settings a step runs with: Refresh here only searches and screens."""
    return "find" if key == "refresh" else key


# ---- where the steps stand -----------------------------------------------------------

def project_statuses(store: Path) -> dict[str, str]:
    """Every step's status, by the project's files as they are now."""
    def work():
        from living_evidence.tools.state.io import load_state, state_path
        return step_statuses(store, load_state(store) if state_path(store).exists() else None)
    return dict(answer(store, "statuses", work))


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
    named below the estimate, so they are not repeated here."""
    would = len(raw.get("would_extract") or [])
    parts = [f"{_studies(would)} would be extracted ({raw.get('chunks_to_send', 0)} chunks)."
             + ("" if "abstract_check" not in (raw.get("planned_calls") or {}) else
                f" {'It' if would == 1 else 'Each'} is then checked against its abstract; the estimate includes that.")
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


def cost_if_found(missing: int, cfg: dict, studies: Iterable[Any] = ()) -> dict:
    """What extracting this many more studies would cost, at the recorded average
    of chunks a study, with the check of these `studies` against their abstracts.
    Calls no model."""
    from living_evidence.tools.cost.estimate import REFERENCE_CHUNK_CHARS, estimate_check, estimate_extraction
    from living_evidence.tools.cost.prices import price_table
    from living_evidence.tools.pipeline.extract_plan import check_work
    from living_evidence.tools.schema.steps import extraction_models, fidelity_model
    models, verify = extraction_models(cfg)
    found = estimate_extraction([REFERENCE_CHUNK_CHARS] * round(3.4 * missing), models,
                                price_table(cfg), verify=verify)
    check = estimate_check([check_work(study) for study in studies], fidelity_model(cfg), price_table(cfg))
    return {"expected": round(found["expected_usd"] + check["expected"], 2),
            "high": round(found["high_usd"] + check["high"], 2),
            "unpriced_models": sorted({*found["unpriced_models"], *check["unpriced_models"]})}


def _outside(store: Path, cfg: dict, cfg_path: Path) -> tuple:
    """What an estimate rests on besides the project's own files: the settings, the
    vocabulary index and the grouping profile."""
    import hashlib
    import json
    from living_evidence.tools.schema.steps import profile_name
    from living_evidence.tools.synthesis.athena import vocabulary_paths
    settings = hashlib.sha256(json.dumps(cfg, sort_keys=True, default=str).encode()).hexdigest()
    return (settings, str(cfg_path), file_signature(vocabulary_paths(cfg, cfg_path)[1]),
            file_signature(profile_name(store, cfg)))


def estimate(key: str, store: Path, cfg: dict, cfg_path: Path, **params: Any) -> dict | None:
    """What a paid step would cost, from its dry run; None for a free step.
    Calls no model. Find's estimate asks PubMed for a count (free), so it is made anew
    each time; the others are kept while nothing they rest on changes."""
    if key in ("find", "refresh"):
        return _estimate(key, store, cfg, cfg_path, **params)
    return answer(store, f"estimate:{key}", lambda: _estimate(key, store, cfg, cfg_path, **params),
                  depends_on=(*_outside(store, cfg, cfg_path), *sorted(params.items())), audit=True)


def _estimate(key: str, store: Path, cfg: dict, cfg_path: Path, **params: Any) -> dict | None:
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
        study_ids = [params["study_id"]] if params.get("study_id") else None
        raw = steps.extract_step(store, cfg, dry_run=True, study_ids=study_ids)
        expected, high = raw["estimated_cost_usd"]["expected"], raw["estimated_cost_usd"]["high"]
        calls = sum(int(value or 0) for value in raw["planned_calls"].values())
        detail = _extract_detail(raw)
        missing = int(raw.get("no_local_fulltext") or 0)
        # A run reads only full text already in the store (the Full text step
        # collects it), so the estimate covers everything the run extracts.
        extra = {"missing_fulltext": missing, "nothing_to_do": not raw.get("would_extract")}
    elif key == CHECK.key:
        study_ids = [params["study_id"]] if params.get("study_id") else None
        raw = steps.fidelity_estimate(store, cfg, study_ids=study_ids)
        expected, high, calls = raw["expected"], raw["high"], raw["calls"]
        asked = raw["asked"]
        detail = f"The abstracts of {_studies(raw['studies'])} are compared with their findings by fixed rules. " + (
            f"A model is asked about {asked:,} of them, for numbers the rules cannot settle." if asked else
            "The rules settle every number, so no model is asked.")
        extra = {"nothing_to_do": not raw["studies"]}
    elif key in ("code", "label"):
        raw = (steps.code_step(store, cfg, cfg_path, dry_run=True) if key == "code"
               else steps.label_step(store, cfg, dry_run=True))
        expected, high = raw["estimated_cost_usd"]["expected"], raw["estimated_cost_usd"]["high"]
        calls = sum(int(value or 0) for value in raw["planned_calls"].values())
        todo = raw.get("to_code", raw.get("to_label"))
        detail = (f"{todo} {'terms' if key == 'code' else 'findings'} to send to the models; "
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

def runner(key: str, store: Path, cfg: dict, cfg_path: Path, *,
           pubmed_fetch: Callable[[str], bytes] | None = None, **params: Any) -> Callable[[Any], Any]:
    """How to run a step in the background: a function of the run's control. With
    `pubmed_fetch`, building the dashboard first asks PubMed (free) for the first
    authors not known yet, to name the studies by."""
    from living_evidence.tools.dashboard.build import build_dashboard
    from living_evidence.tools.schema import steps
    store = Path(store)
    study_ids = [params["study_id"]] if params.get("study_id") else None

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

    def dashboard(control):
        from living_evidence.tools.sources.first_authors import look_up_first_authors
        if pubmed_fetch is not None:
            try:
                look_up_first_authors(store, fetch=pubmed_fetch, api_key=cfg.get("ncbi_api_key"))
            except Exception as exc:       # offline: the studies go by title and year
                print(f"[first authors] not looked up: {type(exc).__name__}", flush=True)
        return build_dashboard(store)

    def synthesize(control):
        control.on_progress({"phase": "synthesize", "i": 0, "n": None, "detail": "grouping"})
        result = steps.synthesize_step(store, cfg, cfg_path)
        dashboard(control)
        return result

    runs: dict[str, Callable[[Any], Any]] = {
        "find": find,
        "fulltext": lambda control: steps.fulltext_step(store, cfg, on_progress=control.on_progress),
        "extract": lambda control: steps.extract_step(store, cfg, on_progress=control.on_progress,
                                                      look_online=False, study_ids=study_ids),
        CHECK.key: lambda control: steps.fidelity_step(store, cfg, on_progress=control.on_progress,
                                                        study_ids=study_ids),
        "code": lambda control: steps.code_step(store, cfg, cfg_path,
                                                on_progress=control.on_progress),
        "label": lambda control: steps.label_step(store, cfg, on_progress=control.on_progress),
        "refresh": refresh,
        "synthesize": synthesize,
        "dashboard": dashboard,
    }
    if key not in runs:
        raise KeyError(f"{key} does not run in the background")
    return runs[key]


def _cost(job) -> str:
    return f"Cost ${job.spent_usd:.2f}."


def _elapsed(job) -> str:
    seconds = int(job.elapsed())
    return f"{seconds // 60} min {seconds % 60} s" if seconds >= 60 else f"{seconds} s"


def _check_in_extract(result: dict) -> str:
    """What the check of the studies just extracted found."""
    check = result.get("abstract_check") or {}
    found, failed = check.get("this_run") or {}, len(check.get("errors") or [])
    text = ""
    if found.get("numbers"):
        text = (f" {found['matched']:,} of {found['numbers']:,} numeric results in {'its abstract' if found['checked'] == 1 else 'their abstracts'} "
                f"{'has' if found['matched'] == 1 else 'have'} a matching finding.")
    if failed:
        text += f" The check against the abstract failed for {_studies(failed)}: run it again on this page."
    return text


def _completeness_counts(result: dict) -> str:
    """What a run of the check against the abstracts found, and what it could not look at."""
    def n(name: str) -> int:
        return int(result.get(name, 0) or 0)
    text = (f"Checked {_studies(n('checked'))}: {n('matched'):,} of {n('numbers'):,} numeric results in the abstracts have a "
            f"matching finding, {n('missing'):,} {'has' if n('missing') == 1 else 'have'} none and {n('different'):,} "
            f"{'has' if n('different') == 1 else 'have'} another value.")
    reasons = [(n("no_full_text"), "no full text"), (n("to_extract"), "not extracted yet"),
               (n("unreadable"), "the study file could not be read")]
    text += "".join(f" {count:,} not checked: {why}." for count, why in reasons if count)
    if n("no_answer"):
        text += f" The model gave no usable answer for {_studies(n('no_answer'))}."
    return text


# Runs that are not steps: what the "Back up & share" page does.
SAVING = {"share": "Sharing", "backup": "Backup", "restore": "Restore"}
PUBLIC_SITE = "public-site"          # the Dashboard step's button
FILING = "fulltext-pdfs"             # PDFs added on the Full text page


def run_title(key: str) -> str:
    step = _RUNS.get(key)
    return step.title if step else {PUBLIC_SITE: "Building the public site", FILING: "Filing PDFs", **SAVING}.get(key, key)


def summary(key: str, job) -> str:
    """One plain sentence (or two) for how a run ended."""
    step = _RUNS.get(key)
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
        aside = r.get("repeats_set_aside", 0)
        return (f"Extracted {_studies(r.get('studies_extracted', 0))}: {r.get('claims', 0)} findings"
                f"{f', {aside} of them set aside as repeats' if aside else ''}.{_check_in_extract(r)} {_cost(job)}")
    if key == CHECK.key and job.study_id:
        return f"Checked this study again. {_cost(job)}"
    if key == CHECK.key:
        return f"{_completeness_counts(r)} {_cost(job)}"
    if key == "code":
        return (f"Every term standardized for {r.get('claims_fully_coded', 0)} of "
                f"{r.get('claims', 0)} findings; {len(r.get('labels_failed') or [])} terms "
                f"failed. {_cost(job)}")
    if key == "label":
        return (f"Classified {r.get('labelled', 0)} estimates ({r.get('unchanged', 0)} were "
                f"already done); {len(r.get('failed') or [])} failed. {_cost(job)}")
    if key == "synthesize":
        counts = r.get("counts") or {}
        return (f"{counts.get('questions', 0)} questions, {counts.get('questions_with_two_ratios', 0)}"
                " with comparable ratios from several studies. The dashboard was rebuilt.")
    if key == "dashboard":
        return "The dashboard was rebuilt."
    if key == PUBLIC_SITE:
        return (f"The public site was written: {r.get('files', 0):,} files, {r.get('bytes', 0) / 1e6:.1f} MB. "
                "The privacy check passed.")
    return "Finished."
