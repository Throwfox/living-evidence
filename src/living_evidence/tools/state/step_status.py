"""Where each pipeline step stands for a project, read from what its store holds.

Used by the web app's pages and by the command line's `status`, so both recommend
the same next step. Reads files only: no model, no network, no writes.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from living_evidence.tools.state.ledger import PhaseStatus

ORDER = ("protocol", "find", "fulltext", "extract", "fidelity", "code", "label", "synthesize",
         "dashboard")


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
    sought, studies to extract, studies with findings but no abstract check (or
    whose findings changed since), findings without current codes or labels."""
    import json
    from living_evidence.tools.claims.curation import active_claim_paths
    from living_evidence.tools.claims.repeats_store import set_aside_claims
    from living_evidence.tools.fidelity.run import check_is_current, load_rows
    from living_evidence.tools.pipeline.extract_run import (
        extraction_decision, fulltext_extraction_pending, fulltext_source_expected)
    from living_evidence.tools.file_memory import shared_node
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
    # An extraction counts as a search only if it looked online.
    extract = state.phases.get("extract")
    times = [_when(sought_status.get("updated_at")),
             _when(extract.last_run) if extract and not extract.counts.get("fulltext_not_sought")
             else None]
    since = max((t for t in times if t is not None), default=None)
    unsought = to_extract = 0
    studies = {}
    for path in sorted((store / "studies").glob("s_*.json")):
        try:
            study = shared_node(path)
        except (OSError, ValueError):
            continue
        studies[study.study_id] = study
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
            claims.append(shared_node(path))
        except (OSError, ValueError):
            continue
    by_study: dict[str, list] = {}
    for claim in claims:
        by_study.setdefault(claim.study_id, []).append(claim)
    aside: dict[str, list] = {}
    for claim in set_aside_claims(store):
        aside.setdefault(claim.study_id, []).append(claim)
    judged = {row.get("study_id") for row in load_rows(store)
              if row.get("study_id") not in studies or check_is_current(
                  row, studies[row["study_id"]], by_study.get(row["study_id"], []),
                  aside.get(row["study_id"], []))}
    uncoded = 0
    for claim in claims:
        codes = read_codes(store, claim.claim_id)
        uncoded += not (codes is not None and _codes_match(codes, claim))
    numeric = [c for c in claims if c.finding is not None and c.finding.value is not None]
    return {"unsought_fulltext": unsought, "to_extract": to_extract, "findings": len(claims),
            "unchecked_studies": len(by_study.keys() - judged),
            "uncoded": uncoded,
            "unlabelled": sum(not label_is_current(read_label(store, c.claim_id), c)
                              for c in numeric)}


def study_steps_waiting(store: Path, study_id: str) -> list[dict[str, Any]]:
    """The steps after extraction that one study still needs, in order, each with how
    many of its findings wait there. Grouping covers the whole project at once."""
    from living_evidence.tools.claims.repeats_store import set_aside_claims
    from living_evidence.tools.fidelity.run import check_is_current, claims_by_study, load_rows
    from living_evidence.tools.file_memory import shared_node
    from living_evidence.tools.synthesis.codes import read_codes
    from living_evidence.tools.synthesis.label_run import label_is_current
    from living_evidence.tools.synthesis.labels import read_label
    from living_evidence.tools.synthesis.synthesize import _codes_match
    store = Path(store)
    study = shared_node(store / "studies" / f"{study_id}.json")
    claims = claims_by_study(store).get(study_id, [])
    row = next((r for r in load_rows(store) if r.get("study_id") == study_id), None)
    unchecked = len(claims) if row is None or not check_is_current(
        row, study, claims, set_aside_claims(store, study_id)) else 0
    uncoded = 0
    for claim in claims:
        codes = read_codes(store, claim.claim_id)
        uncoded += not (codes is not None and _codes_match(codes, claim))
    unlabelled = sum(not label_is_current(read_label(store, c.claim_id), c) for c in claims
                     if c.finding is not None and c.finding.value is not None)
    waiting = [{"key": key, "findings": n} for key, n in
               (("fidelity", unchecked), ("code", uncoded), ("label", unlabelled)) if n]
    if uncoded or unlabelled or not synthesis_current(store):
        waiting.append({"key": "synthesize", "findings": len(claims)})
    return waiting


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
    for key in ORDER:
        if statuses.get(key) in ("to run", "out of date"):
            return key
    return None
