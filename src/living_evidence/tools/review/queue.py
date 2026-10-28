"""Build the ordered review queue from a store's flagged claims: a `correctness`
tier (extraction_check mismatch/unsupported, one-at-a-time) then `groups`
(remaining flagged claims clustered by study, batch-reviewable). Pure read; the
skill walks the result and records verdicts via reviews_io.record_verdict.
Reuses generate.py's bundle helpers so the in-session bundle matches the HTML."""
from __future__ import annotations

import json
from pathlib import Path

from living_evidence.tools.claims.role import include_claim
from living_evidence.tools.review.generate import _claim_payload, _links
from living_evidence.tools.review.reviews_io import reviews_path
from living_evidence.tools.review.workload import (
    assessment_for_claim,
    classify_claims,
    decision_for_claim,
    human_review_candidate_paths,
    workload_counts,
)
from living_evidence.tools.schema.mdio import read_node

_CORRECTNESS = ("mismatch", "unsupported", "technical_failure")
_CORR_ORDER = {"mismatch": 0, "unsupported": 1, "technical_failure": 2}


def _bundle(claim, study, review_workload: dict | None = None) -> dict:
    b = _claim_payload(claim, review_workload=review_workload)
    b["review_reasons"] = list(claim.review_reasons)
    ec = claim.extraction_check
    if ec:
        check = {"status": ec.status, "note": ec.note}
        for field in ("checked_at", "backend", "model", "attempts", "failure_type",
                      "cause", "prompt_version", "input_reference"):
            value = getattr(ec, field)
            if value is not None:
                check[field] = value
        if ec.call_trace:
            check["call_trace"] = ec.call_trace
        b["extraction_check"] = check
    else:
        b["extraction_check"] = None
    b["study_id"] = claim.study_id
    b["study_title"] = study.title if study else None
    b["links"] = _links(study.identifiers) if study else []
    return b


def build_queue(store_dir: str | Path, slug: str,
                roles: set[str] | None = None,
                actionable_only: bool = False) -> dict:
    """`roles` (from `--outcomes`) focuses the queue on claims of the given
    derived roles (None = all); subgroup/sensitivity sub-results are dropped from
    both the tiers and the `flagged` count when out of scope."""
    store = Path(store_dir)
    studies = {}
    for sf in sorted((store / "studies").glob("s_*.json")):
        s = read_node(sf)
        studies[s.study_id] = s

    recorded: dict[str, dict] = {}
    rp = reviews_path(store_dir, slug)
    if rp.exists():
        data = json.loads(rp.read_text(encoding="utf-8"))
        recorded = dict(data.get("claims") or {})

    selected_claims = []
    for cf in human_review_candidate_paths(store):
        claim = read_node(cf)
        if include_claim(claim, roles):
            selected_claims.append(claim)
    assessments = classify_claims(
        selected_claims, recorded_decisions=recorded,
        collision_reference_claims=[read_node(path)
                                    for path in human_review_candidate_paths(store)])

    flagged = skipped = 0
    correctness = []
    rest = []
    for c in selected_claims:
        if not c.needs_review:
            continue
        flagged += 1
        assessment = assessment_for_claim(assessments, c)
        if actionable_only and not assessment["human_review_required"]:
            continue
        decision = decision_for_claim(recorded, c)
        scope_resolved = (c.relevance.disposition != "uncertain" or
                          (decision or {}).get("relevance_disposition") in
                          ("protocol_specific", "out_of_scope"))
        if decision and decision.get("verdict") and scope_resolved:
            skipped += 1
            continue
        ec = c.extraction_check
        status = ec.status if ec else None
        if status in _CORRECTNESS:
            correctness.append(c)
        else:
            rest.append(c)

    correctness.sort(key=lambda c: (_CORR_ORDER.get(c.extraction_check.status, 9),
                                    c.content_key or ""))
    correctness_items = [_bundle(c, studies.get(c.study_id),
                                 assessment_for_claim(assessments, c))
                         for c in correctness]

    by_study: dict[str, list] = {}
    for c in rest:
        by_study.setdefault(c.study_id, []).append(c)
    groups = []
    misc = []
    for sid, claims in by_study.items():
        if len(claims) == 1:
            misc.append(claims[0])
            continue
        shared = set(claims[0].review_reasons)
        for c in claims[1:]:
            shared &= set(c.review_reasons)
        study = studies.get(sid)
        groups.append({
            "group_key": f"study:{sid}",
            "study_title": study.title if study else None,
            "shared_reasons": sorted(shared),
            "items": [_bundle(c, study, assessment_for_claim(assessments, c))
                      for c in claims],
        })
    groups.sort(key=lambda g: -len(g["items"]))
    if misc:
        groups.append({
            "group_key": "misc", "study_title": None, "shared_reasons": [],
            "items": [_bundle(c, studies.get(c.study_id),
                              assessment_for_claim(assessments, c)) for c in misc],
        })

    remaining = len(correctness_items) + sum(len(g["items"]) for g in groups)
    counts = {"flagged": flagged, "recorded": skipped, "remaining": remaining}
    if actionable_only:
        counts["workload"] = workload_counts(assessments.values(), raw_only=True)
    return {
        "slug": slug,
        "counts": counts,
        "tiers": [
            {"tier": "correctness", "label": "Extraction-check failures",
             "items": correctness_items},
            {"tier": "groups", "label": "Flag clusters", "groups": groups},
        ],
    }
