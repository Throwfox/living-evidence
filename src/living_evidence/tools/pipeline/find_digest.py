"""FIND + DIGEST runner: two streams -> studies/ + _queue/ + _rejected/ + trials/."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json

from living_evidence.tools.digest.fetch import digest
from living_evidence.tools.audit import start_run, write_artifact
from living_evidence.tools.digest.gate import CitationGate, gate_study, probe_gate
from living_evidence.tools.find.relevance import (
    JudgeUnreachable, RelevanceJudge, ScreeningProtocol, coerce_protocol,
)
from living_evidence.tools.sources.design import DEFAULT_EXCLUDED_TIERS, _code_for as _design_code
from living_evidence.tools.parallel import copy_for_worker, side_by_side
from living_evidence.tools.pipeline.link import link_studies_trials
from living_evidence.tools.review.abstract import review_key
from living_evidence.tools.review.screening import (
    load_screening, manual_relevance, set_findings_aside)
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Relevance
from living_evidence.tools.sources.dedup import dedup_to_studies
from living_evidence.tools.sources.records import SourceRecord, TrialRecord
from living_evidence.tools.sources.trials import trials_from_records


def _place(study, target: Path, others: tuple[Path, ...], body: str | None = None) -> None:
    """Write the study to its bucket and remove any stale copy of the same
    study_id from the other buckets. Without this, a study that changes
    classification across re-runs (e.g. rejected -> accepted after a scope
    broadening, or queued -> accepted after a gate fix) would linger in both
    its old and new bucket, corrupting downstream reads.
    """
    write_node(study, target / f"{study.study_id}.json", body=body)
    stale_name = f"{study.study_id}.json"
    for d in others:
        stale = d / stale_name
        if stale.exists():
            stale.unlink()


DEFAULT_REVIEW_MIN_CONFIDENCE = 0.90


def _review_flags(study, min_confidence: float) -> list[str]:
    """Reasons an accepted study should be surfaced for human review: low judge
    confidence, reviewer disagreement (tiebreak), an unjudged keep (judge
    outage), or a preprint (unreviewed source). Empty list = no flag.
    """
    reasons: list[str] = []
    rel = study.relevance
    if rel is not None:
        if rel.relevant is None:
            reasons.append("unjudged (judge unreachable)")
        if rel.confidence is not None and rel.confidence < min_confidence:
            reasons.append(f"low confidence ({rel.confidence})")
        if (rel.reason or "").startswith("TIEBREAK"):
            reasons.append("reviewer disagreement (tiebreak)")
    # Preprint is authoritative on venue_type (a preprint can still verify by its
    # own DOI/PMID, so verification.status is not the right signal).
    venue = getattr(study.venue_type, "value", study.venue_type)
    if venue == "preprint" or (study.verification is not None
                               and study.verification.status == "preprint"):
        reasons.append("preprint (not peer-reviewed)")
    return reasons


def _abstract_for(study, records: list[SourceRecord]) -> str | None:
    return next(
        (r.abstract for r in records
         if (r.pmid and r.pmid == study.identifiers.get("pmid"))
         or (r.doi and (r.doi.strip().lower() == study.identifiers.get("doi")))),
        None,
    )


def _excluded_class(study, excluded: set[str]) -> str | None:
    """The study's class, else its design, when the focus leaves it out."""
    return next((name for name in (study.study_class, study.study_design)
                 if name is not None and name in excluded), None)


def run_find_digest(records: list[SourceRecord], trials: list[TrialRecord],
                    gate: CitationGate, store_dir: str | Path,
                    judge: RelevanceJudge | None = None,
                    query: str = "",
                    scope: "ScreeningProtocol | str | None" = None,
                    excluded_tiers: "set[str] | None" = None,
                    review_min_confidence: float = DEFAULT_REVIEW_MIN_CONFIDENCE,
                    retrieval_audit: dict | None = None,
                    on_progress=None,
                    workers: int = 1,
                    ) -> dict:
    """Dedup publications, build + cross-link trials, judge relevance (optional),
    gate the relevant studies, and write the store.

    Each study is first screened by design tier (publication type + title): tiers
    in `excluded_tiers` (default: narrative reviews + editorials/comments) are
    rejected up front, deterministically, before any LLM call. If `judge` is
    provided, the survivors are judged against `query`/`scope` BEFORE the citation
    gate: off-topic studies go to `_rejected/` and are never gated. `scope` is the
    screening intent — a ScreeningProtocol (carrying the full PICOS +
    inclusion/exclusion) or a plain scope string. Judging is fail-OPEN — a
    `JudgeUnreachable` keeps the study (marked unjudged) and lets it proceed.

    `workers` records are judged at the same time. The rest (the citation gate, the
    files, the counts) stays on this thread, record after record. A judge without
    `for_worker` judges one record at a time.
    """
    scope_label = (coerce_protocol(scope).label if scope is not None else "") or query
    excluded = DEFAULT_EXCLUDED_TIERS if excluded_tiers is None else set(excluded_tiers)
    store = Path(store_dir)
    studies_dir = store / "studies"
    queue_dir = store / "_queue"
    rejected_dir = store / "_rejected"
    trials_dir = store / "trials"
    for d in (studies_dir, queue_dir, rejected_dir, trials_dir):
        d.mkdir(parents=True, exist_ok=True)

    run_id, run_dir = start_run(store, "find")

    run_time = datetime.now(timezone.utc).isoformat()
    dedup_audit: list[dict] = []
    studies = dedup_to_studies(records, query=query, retrieved_at=run_time,
                               audit=dedup_audit)
    if retrieval_audit is None:
        retrieval_audit = {
            "source": "provided_records", "query": query,
            "records": {
                str(r.raw_id or r.pmid or r.doi or i): {
                    "attempts": None, "final_disposition": "provided_to_pipeline"
                } for i, r in enumerate(records)
            },
        }
    trial_nodes = trials_from_records(trials)
    link_studies_trials(studies, trial_nodes)

    # Trials are surveillance only: written as-is, never judged or gated.
    for t in trial_nodes:
        write_node(t, trials_dir / f"{t.trial_id}.json")

    # Fail closed, and before any screening is paid for: if the gate cannot
    # answer one real lookup, stop here (raises GateUnreachable).
    probe_gate(gate, studies)

    accepted = queued = rejected = flagged = 0
    screening_audit: list[dict] = []
    # A person's decision about a record stands: it is not screened again (or paid for).
    by_hand = load_screening(store)
    protocol = coerce_protocol(scope)
    frozen_protocol = protocol.render() if protocol is not None else (scope_label or query)
    abstracts = [_abstract_for(study, records) for study in studies]

    def judged(pair) -> tuple[Relevance | None, str | None, list]:
        """The judge's answer about one record, or why there is none, and its trace."""
        study, abstract = pair
        own = copy_for_worker(judge) if workers > 1 else judge
        try:
            return own.judge(query, scope, study.title, abstract), None, []
        except JudgeUnreachable as exc:
            return None, str(exc), getattr(own, "last_trace", [])

    # Only the records a judge is really asked about; the loop takes the answers in order.
    to_judge = [] if judge is None else [
        pair for pair in zip(studies, abstracts)
        if by_hand.get(review_key(pair[0])) is None and _excluded_class(pair[0], excluded) is None]
    if copy_for_worker(judge) is None:
        workers = 1
    with side_by_side(judged, to_judge, workers) as answers:
        for ordinal, (study, abstract) in enumerate(zip(studies, abstracts), start=1):
            if on_progress is not None:
                on_progress({"phase": "find", "i": ordinal, "n": len(studies),
                             "detail": f"screening record {ordinal} of {len(studies)}"})
            frozen_input = {
                "protocol": frozen_protocol,
                "search_scope": query,
                "title": study.title,
                "abstract": abstract,
            }
            frozen_json = json.dumps(frozen_input, sort_keys=True, ensure_ascii=False)
            input_sha256 = hashlib.sha256(frozen_json.encode()).hexdigest()
            study = study.model_copy(update={
                "screening_input": frozen_input,
                "screening_input_sha256": input_sha256,
                "screening_run_id": run_id,
            })
            screen_event = {
                "study_id": study.study_id,
                "input": frozen_input,
                "input_sha256": input_sha256,
                "human_input_ref": "this frozen input",
                "model_input_ref": "this frozen input",
                "decisions": [],
            }
            made = by_hand.get(review_key(study))
            if made is not None:
                study = study.model_copy(update={"relevance": manual_relevance(made)})
                screen_event["decisions"].append({
                    "reviewer": "manual", "output": study.relevance.model_dump(mode="json")})
                if made["decision"] == "exclude":
                    screen_event["final_disposition"] = "rejected"
                    screen_event["final_decision"] = study.relevance.model_dump(mode="json")
                    screening_audit.append(screen_event)
                    set_findings_aside(store, study.study_id)
                    _place(study, rejected_dir, (studies_dir, queue_dir))
                    rejected += 1
                    continue
            # Layer-1 deterministic screen: a study whose class (or design subtype) is
            # already known AND excluded by the focus is rejected before the (costly) judge.
            elif (matched := _excluded_class(study, excluded)) is not None:
                study = study.model_copy(update={"relevance": Relevance(
                    relevant=False,
                    reason=f"excluded by study class: {matched}",
                    judged_against=scope_label,
                    screened_at=run_time, screening_method="design_rule")})
                screen_event["decisions"].append({
                    "reviewer": "design_rule", "output": study.relevance.model_dump(mode="json")
                })
                screen_event["final_disposition"] = "rejected"
                screen_event["final_decision"] = study.relevance.model_dump(mode="json")
                screening_audit.append(screen_event)
                _place(study, rejected_dir, (studies_dir, queue_dir))
                rejected += 1
                continue

            if judge is not None and made is None:
                verdict, outage, trace = next(answers)
                if verdict is None:
                    verdict = Relevance(relevant=None, reason=f"judge unreachable: {outage}",
                                        judged_against=scope_label, screened_at=run_time,
                                        screening_method="judge_unreachable",
                                        decision_trace=trace)
                else:
                    verdict = verdict.model_copy(update={
                        "screened_at": verdict.screened_at or run_time,
                        "screening_method": verdict.screening_method or "judge",
                    })
                screen_event["decisions"].extend(verdict.decision_trace or [{
                    "reviewer": "judge", "output": verdict.model_dump(mode="json")
                }])
                # Layer-2 backstop: adopt the judge's class/design only when Layer 1
                # left the study unclassified.
                upd: dict = {"relevance": verdict}
                if study.study_class is None and verdict.study_class is not None:
                    upd["study_class"] = verdict.study_class
                    upd["study_design"] = verdict.study_design
                    upd["design_code"] = _design_code(verdict.study_class, verdict.study_design)
                study = study.model_copy(update=upd)

                # If the judge resolved a class (or design) that the focus excludes, reject now.
                if (matched := _excluded_class(study, excluded)) is not None:
                    study = study.model_copy(update={"relevance": Relevance(
                        relevant=False,
                        reason=f"excluded by study class: {matched}",
                        judged_against=scope_label,
                        screened_at=run_time, screening_method="judge_class_rule")})
                    screen_event["decisions"].append({
                        "reviewer": "judge_class_rule",
                        "output": study.relevance.model_dump(mode="json"),
                    })
                    screen_event["final_disposition"] = "rejected"
                    screen_event["final_decision"] = study.relevance.model_dump(mode="json")
                    screening_audit.append(screen_event)
                    _place(study, rejected_dir, (studies_dir, queue_dir))
                    rejected += 1
                    continue

                if verdict.relevant is False:  # explicit False only; None (unjudged) proceeds
                    screen_event["final_disposition"] = "rejected"
                    screen_event["final_decision"] = verdict.model_dump(mode="json")
                    screening_audit.append(screen_event)
                    _place(study, rejected_dir, (studies_dir, queue_dir))
                    rejected += 1
                    continue

                # Fail-OPEN: still unclassified after the judge -> keep, flag for a human.
                if study.study_class is None:
                    study = study.model_copy(update={
                        "needs_review": True,
                        "review_reasons": [*study.review_reasons,
                                           "study class unresolved (Layer-1 None + judge unclassified)"],
                    })

            digested, body = digest(study, abstract=abstract, full_text=None)
            gated, accept = gate_study(digested, gate)
            if accept:
                reasons = _review_flags(gated, review_min_confidence)
                # Merge with any pre-gate reasons already on the study (e.g. fail-open class flag).
                all_reasons = [*gated.review_reasons, *reasons]
                if all_reasons:
                    gated = gated.model_copy(update={"needs_review": True,
                                                     "review_reasons": all_reasons})
                    if reasons:  # only count flagged when _review_flags itself had something
                        flagged += 1
                _place(gated, studies_dir, (queue_dir, rejected_dir), body=body)
                accepted += 1
                screen_event["final_disposition"] = "accepted"
                screen_event["final_decision"] = (gated.relevance.model_dump(mode="json")
                                                    if gated.relevance else None)
            else:
                _place(gated, queue_dir, (studies_dir, rejected_dir), body=body)
                queued += 1
                screen_event["final_disposition"] = "queued"
                screen_event["final_decision"] = (gated.relevance.model_dump(mode="json")
                                                    if gated.relevance else None)
            if not screen_event["decisions"]:
                screen_event["decisions"].append({
                    "reviewer": "no_judge", "output": None,
                    "note": "No relevance judge configured; citation gate determined placement.",
                })
            screening_audit.append(screen_event)

    write_artifact(run_dir / "screening-ledger.json", screening_audit)
    study_dispositions = {x["study_id"]: x["final_disposition"] for x in screening_audit}
    for item in dedup_audit:
        item["pipeline_final_disposition"] = study_dispositions.get(item["study_id"])
    write_artifact(run_dir / "retrieval-ledger.json", {
        **retrieval_audit, "deduplication": dedup_audit,
    })
    result = {"accepted": accepted, "queued": queued, "rejected": rejected,
              "flagged": flagged, "total": len(studies), "trials": len(trial_nodes),
              "run_id": run_id,
              "retrieval_unresolved": len(retrieval_audit.get("missing_ids", []))}
    write_artifact(run_dir / "result.json", result)
    return result
