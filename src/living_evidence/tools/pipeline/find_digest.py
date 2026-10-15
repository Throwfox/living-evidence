"""FIND + DIGEST runner: two streams -> studies/ + _queue/ + _rejected/ + trials/."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json

from living_evidence.tools.digest.fetch import digest
from living_evidence.tools.audit import start_run, write_artifact
from living_evidence.tools.digest.gate import CitationGate, gate_study
from living_evidence.tools.find.relevance import (
    JudgeUnreachable, RelevanceJudge, ScreeningProtocol, coerce_protocol, mark_excluded,
)
from living_evidence.tools.sources.design import (
    DEFAULT_EXCLUDED_TIERS, _code_for as _design_code, excluded_match,
)
from living_evidence.tools.pipeline.link import link_studies_trials
from living_evidence.tools.progress import _noop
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
    """Reasons an accepted OR queued study should be surfaced for human review:
    low judge confidence, reviewer disagreement (tiebreak), an unjudged keep
    (judge outage), flags raised by the judge itself (e.g. a single surviving
    reviewer), or a preprint (unreviewed source). Empty list = no flag.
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
        reasons.extend(f for f in rel.flags if f not in reasons)
    # Preprint is authoritative on venue_type (a preprint can still verify by its
    # own DOI/PMID, so verification.status is not the right signal).
    venue = getattr(study.venue_type, "value", study.venue_type)
    if venue == "preprint" or (study.verification is not None
                               and study.verification.status == "preprint"):
        reasons.append("preprint (not peer-reviewed)")
    return reasons


def _abstract_for(study, records: list[SourceRecord]) -> str | None:
    # Skip members with no abstract: a merged study's first record may be a
    # WoS hit (no abstracts) while its PubMed twin has one.
    return next(
        (r.abstract for r in records
         if r.abstract and ((r.pmid and r.pmid == study.identifiers.get("pmid"))
                            or (r.doi and (r.doi.strip().lower() == study.identifiers.get("doi"))))),
        None,
    )


def run_find_digest(records: list[SourceRecord], trials: list[TrialRecord],
                    gate: CitationGate, store_dir: str | Path,
                    judge: RelevanceJudge | None = None,
                    query: str = "",
                    scope: "ScreeningProtocol | str | None" = None,
                    excluded_tiers: "set[str] | None" = None,
                    review_min_confidence: float = DEFAULT_REVIEW_MIN_CONFIDENCE,
                    retrieval_audit: dict | None = None,
                    on_progress=_noop,
                    ) -> dict:
    """Dedup publications, build + cross-link trials, judge relevance (optional),
    gate the relevant studies, and write the store. `on_progress` receives one
    event per study screened (stage "screen").

    Each study is first screened by design tier (publication type + title): tiers
    in `excluded_tiers` (default: narrative reviews + editorials/comments) are
    rejected up front, deterministically, before any LLM call. If `judge` is
    provided, the survivors are judged against `query`/`scope` BEFORE the citation
    gate: off-topic studies go to `_rejected/` and are never gated. `scope` is the
    screening intent — a ScreeningProtocol (carrying the full PICOS +
    inclusion/exclusion) or a plain scope string. Judging is fail-OPEN — a
    `JudgeUnreachable` keeps the study (marked unjudged) and lets it proceed.
    The active design exclusions are passed to the judge via the protocol. A
    reviewer-assessed class/design that is excluded also rejects the study (the
    stored deterministic class is never overwritten), and the judge's output
    (confidence, audit trail, flags) is preserved on the rejected record. Review
    flags apply to accepted and queued studies alike.
    """
    scope_label = (coerce_protocol(scope).label if scope is not None else "") or query
    excluded = DEFAULT_EXCLUDED_TIERS if excluded_tiers is None else set(excluded_tiers)
    # Tell the reviewers which designs the pipeline will screen out, so they
    # re-assess design against the live policy (the pipeline still does the
    # rejection). With no usable scope (None, an empty string, or an empty
    # protocol) the query becomes the scope summary — identical to the old
    # fallback label.
    if judge is not None and excluded:
        proto = coerce_protocol(scope)
        if proto is None or not proto.render():
            proto = ScreeningProtocol(scope_string=query)
        scope = proto.model_copy(update={"design_exclusions": sorted(excluded)})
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

    accepted = queued = rejected = flagged = 0
    screening_audit: list[dict] = []
    protocol = coerce_protocol(scope)
    frozen_protocol = protocol.render() if protocol is not None else (scope_label or query)
    on_progress({"phase": "find", "stage": "screen", "i": 0, "n": len(studies)})
    for _k, study in enumerate(studies, 1):
        on_progress({"phase": "find", "stage": "screen", "i": _k, "n": len(studies),
                     "item": study.title or study.study_id})
        abstract = _abstract_for(study, records)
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
        # Layer-1 deterministic screen: a study whose class (or design subtype) is
        # already known AND excluded by the focus is rejected before the (costly) judge.
        matched = excluded_match(study.study_class, study.study_design, excluded)
        if matched:
            study = study.model_copy(update={"relevance": mark_excluded(
                None, matched, scope_label).model_copy(update={
                    "screened_at": run_time, "screening_method": "design_rule"})})
            screen_event["decisions"].append({
                "reviewer": "design_rule", "output": study.relevance.model_dump(mode="json")
            })
            screen_event["final_disposition"] = "rejected"
            screen_event["final_decision"] = study.relevance.model_dump(mode="json")
            screening_audit.append(screen_event)
            _place(study, rejected_dir, (studies_dir, queue_dir))
            rejected += 1
            continue

        if judge is not None:
            try:
                verdict = judge.judge(query, scope, study.title, abstract)
            except JudgeUnreachable as exc:
                verdict = Relevance(relevant=None, reason=f"judge unreachable: {exc}",
                                    judged_against=scope_label, screened_at=run_time,
                                    screening_method="judge_unreachable",
                                    decision_trace=getattr(judge, "last_trace", []))
            else:
                verdict = verdict.model_copy(update={
                    "screened_at": verdict.screened_at or run_time,
                    "screening_method": verdict.screening_method or "judge",
                })
            screen_event["decisions"].extend(verdict.decision_trace or [{
                "reviewer": "judge", "output": verdict.model_dump(mode="json")
            }])
            # A class/design only ONE reviewer supplied is never adopted and never
            # excludes (D1): it stays on `verdict` for the auditor.
            agreed_class = (None if "study_class" in verdict.unconfirmed_fields
                            else verdict.study_class)
            agreed_design = (None if "study_design" in verdict.unconfirmed_fields
                             else verdict.study_design)
            # Layer-2 backstop: adopt the judge's class/design only when Layer 1
            # left the study unclassified.
            layer1_class = study.study_class
            upd: dict = {"relevance": verdict}
            if study.study_class is None and agreed_class is not None:
                upd["study_class"] = agreed_class
                upd["study_design"] = agreed_design
                upd["design_code"] = _design_code(agreed_class, agreed_design)
            study = study.model_copy(update=upd)

            # Reject on the stored class/design (Layer 1, or adopted from the judge) or on
            # the reviewers' agreed class. A stored deterministic class is never overwritten.
            matched = (excluded_match(study.study_class, study.study_design, excluded)
                       or excluded_match(agreed_class, agreed_design, excluded))
            if matched:
                via = "reviewer-assessed" + (f"; deterministic class: {layer1_class}" if layer1_class else "")
                study = study.model_copy(update={"relevance": mark_excluded(
                    verdict, matched, scope_label, via=via).model_copy(update={
                        "screened_at": run_time, "screening_method": "judge_class_rule"})})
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

            # Fail-OPEN (after the off-topic rejection, so rejected studies are not
            # flagged): the only thing saving the study is that the excluded value
            # came from one reviewer alone -> keep it, flag it for a human.
            single = excluded_match(verdict.study_class, verdict.study_design, excluded)
            if single:
                reason = (f"design '{single}' excluded by policy but supplied by one "
                          f"reviewer only; kept for review")
                if reason not in study.review_reasons:
                    study = study.model_copy(update={
                        "needs_review": True,
                        "review_reasons": [*study.review_reasons, reason]})

            # Fail-OPEN: still unclassified after the judge -> keep, flag for a human.
            if study.study_class is None:
                study = study.model_copy(update={
                    "needs_review": True,
                    "review_reasons": [*study.review_reasons,
                                       "study class unresolved (Layer-1 None + judge unclassified)"],
                })

        digested, body = digest(study, abstract=abstract, full_text=None)
        gated, accept = gate_study(digested, gate)
        reasons = _review_flags(gated, review_min_confidence)
        # Merge with pre-gate reasons already on the study (e.g. the unresolved-class flag).
        all_reasons = [*gated.review_reasons, *(r for r in reasons if r not in gated.review_reasons)]
        if all_reasons:
            gated = gated.model_copy(update={"needs_review": True,
                                             "review_reasons": all_reasons})
        if accept:
            if reasons:  # `flagged` keeps counting accepted-and-flagged studies only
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
