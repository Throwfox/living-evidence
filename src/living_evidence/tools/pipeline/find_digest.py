"""FIND + DIGEST runner: two streams -> studies/ + _queue/ + _rejected/ + trials/."""
from __future__ import annotations

from pathlib import Path

from living_evidence.tools.digest.fetch import digest
from living_evidence.tools.digest.gate import CitationGate, gate_study
from living_evidence.tools.find.relevance import (
    JudgeUnreachable, RelevanceJudge, ScreeningProtocol, coerce_protocol,
)
from living_evidence.tools.sources.design import DEFAULT_EXCLUDED_TIERS, _code_for as _design_code
from living_evidence.tools.pipeline.link import link_studies_trials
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
                    review_min_confidence: float = DEFAULT_REVIEW_MIN_CONFIDENCE
                    ) -> dict[str, int]:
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

    studies = dedup_to_studies(records)
    trial_nodes = trials_from_records(trials)
    link_studies_trials(studies, trial_nodes)

    # Trials are surveillance only: written as-is, never judged or gated.
    for t in trial_nodes:
        write_node(t, trials_dir / f"{t.trial_id}.json")

    accepted = queued = rejected = flagged = 0
    for study in studies:
        # Layer-1 deterministic screen: a study whose class (or design subtype) is
        # already known AND excluded by the focus is rejected before the (costly) judge.
        if (study.study_class is not None and study.study_class in excluded) or \
           (study.study_design is not None and study.study_design in excluded):
            matched = study.study_class if (study.study_class is not None and study.study_class in excluded) \
                else study.study_design
            study = study.model_copy(update={"relevance": Relevance(
                relevant=False,
                reason=f"excluded by study class: {matched}",
                judged_against=scope_label)})
            _place(study, rejected_dir, (studies_dir, queue_dir))
            rejected += 1
            continue

        abstract = _abstract_for(study, records)

        if judge is not None:
            try:
                verdict = judge.judge(query, scope, study.title, abstract)
            except JudgeUnreachable as exc:
                verdict = Relevance(relevant=None, reason=f"judge unreachable: {exc}",
                                    judged_against=scope_label)
            # Layer-2 backstop: adopt the judge's class/design only when Layer 1
            # left the study unclassified.
            upd: dict = {"relevance": verdict}
            if study.study_class is None and verdict.study_class is not None:
                upd["study_class"] = verdict.study_class
                upd["study_design"] = verdict.study_design
                upd["design_code"] = _design_code(verdict.study_class, verdict.study_design)
            study = study.model_copy(update=upd)

            # If the judge resolved a class (or design) that the focus excludes, reject now.
            if (study.study_class is not None and study.study_class in excluded) or \
               (study.study_design is not None and study.study_design in excluded):
                matched = study.study_class if (study.study_class is not None and study.study_class in excluded) \
                    else study.study_design
                study = study.model_copy(update={"relevance": Relevance(
                    relevant=False,
                    reason=f"excluded by study class: {matched}",
                    judged_against=scope_label)})
                _place(study, rejected_dir, (studies_dir, queue_dir))
                rejected += 1
                continue

            if verdict.relevant is False:  # explicit False only; None (unjudged) proceeds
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
        else:
            _place(gated, queue_dir, (studies_dir, rejected_dir), body=body)
            queued += 1

    return {"accepted": accepted, "queued": queued, "rejected": rejected,
            "flagged": flagged, "total": len(studies), "trials": len(trial_nodes)}
