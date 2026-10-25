"""Resolve extraction defects without sending them to the scientific reviewers."""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from living_evidence.tools.audit import write_artifact
from living_evidence.tools.claim_policy import assess_claim_content
from living_evidence.tools.claims.hierarchy import attach_hierarchy
from living_evidence.tools.pipeline.extract_run import (
    _indexed_path, _verify_claim, local_fulltext,
)
from living_evidence.tools.review.workload import (
    REMEDIATION_REQUIRED, assessment_for_claim, classify_claims, workload_counts,
)
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import ClaimRemediation, Finding, Verification


POLICY_VERSION = "claim-remediation-v1"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def infer_effect_measure(claim) -> str | None:
    """Infer a conservative reported measure from the anchored result text."""
    finding = claim.finding
    if finding is None or finding.value is None or finding.effect:
        return finding.effect if finding else None
    raw_text = " ".join((finding.quote or "", claim.outcome.label or "",
                         finding.direction or ""))
    text = raw_text.casefold()
    if (re.search(r"\bOR\b", raw_text)
            or re.search(r"\b(?:adjusted\s+)?odds ratio\b|\baor\b", text)):
        return "OR"
    rules = (
        ("number needed to harm", r"\bnumber needed to harm\b|\bnnh\b"),
        ("HR", r"\b(?:adjusted\s+)?hazard ratio\b|\bahr\b|\bhr\b"),
        ("IRR", r"\bincidence rate ratio\b|\birr\b"),
        ("RR", r"\b(?:adjusted\s+)?risk ratio\b|\brelative risk\b|\brr\b"),
        ("RD", r"\b(?:absolute\s+)?risk difference\b|\brate difference\b|"
               r"\bmore patients?\b|\bexcess (?:cancer )?risk\b"),
        ("incidence rate", r"\bincidence rate\b|\bcases? per \d|"
                           r"\bevents? per \d|\bperson[- ]years?\b"),
        ("mean change", r"\bchange in\b|\bmean change\b"),
        ("rate ratio", r"\b(?:lower|higher) rate\b|\brate reduction\b"),
        ("proportion", r"\bproportion\b|\bprevalence\b"),
        ("absolute risk", r"\babsolute risk\b|\brisk of .+ per 100\b"),
        ("event count", r"\bhistology distribution\b|\btotal\b"),
    )
    for measure, pattern in rules:
        if re.search(pattern, text):
            return measure
    # A confidence interval crossing below zero cannot describe a ratio.
    if finding.ci and finding.ci[0] < 0:
        return "RD"
    # Percent-valued anchored estimates are descriptive proportions when no
    # comparative measure is stated.
    if "%" in (finding.quote or ""):
        return "proportion"
    return None


def _numeric_value_supported(finding: Finding) -> bool:
    """Recognize a literal value or a reversible percent-to-ratio statement."""
    if finding.value is None:
        return True
    quote = (finding.quote or "").replace("·", ".").replace("−", "-")
    number = format(float(finding.value), ".12g")
    if re.search(rf"(?<![\d.]){re.escape(number)}(?![\d.])", quote):
        return True
    delta = round(abs(1.0 - float(finding.value)) * 100, 8)
    delta_text = format(delta, ".12g")
    return bool(re.search(
        rf"(?<![\d.]){re.escape(delta_text)}\s*%\s*(?:lower|higher)",
        quote, re.IGNORECASE))


def repair_supported_content(claim) -> tuple[Any, str | None]:
    """Repair deterministic content defects on a source-supported Claim."""
    content = assess_claim_content(claim)
    if content.disposition == "complete":
        return claim, None
    finding = claim.finding
    if (finding is not None and finding.value is not None
            and content.reasons == ["quantitative finding has no effect measure"]):
        measure = infer_effect_measure(claim)
        if measure:
            updated = claim.model_copy(update={
                "finding": finding.model_copy(update={"effect": measure}),
            })
            updated = updated.model_copy(update={
                "content_assessment": assess_claim_content(updated),
            })
            return attach_hierarchy(updated), f"inferred effect measure: {measure}"
        if finding.direction and finding.quote and not _numeric_value_supported(finding):
            updated = claim.model_copy(update={
                "finding": finding.model_copy(update={"value": None, "ci": None}),
            })
            updated = updated.model_copy(update={
                "content_assessment": assess_claim_content(updated),
            })
            return attach_hierarchy(updated), "removed ungrounded numeric value; retained qualitative finding"
    return claim.model_copy(update={"content_assessment": content}), None


def verification_evidence_changed(claim) -> bool:
    """Whether a valid finding anchor appeared after the recorded verification."""
    current = any(span.valid and span.field == "finding" for span in claim.evidence)
    reference = (claim.extraction_check.input_reference
                 if claim.extraction_check else None)
    prior = reference.get("evidence", []) if isinstance(reference, dict) else []
    prior_valid = any(
        isinstance(item, dict) and item.get("valid")
        and item.get("field") == "finding" for item in prior
    )
    return current and not prior_valid


def _remediation(claim, disposition: str, reason: str, *, now: str,
                 method: str) -> ClaimRemediation:
    check = claim.extraction_check
    return ClaimRemediation(
        disposition=disposition,
        reason=reason,
        resolved_at=now,
        method=method,
        prior_verification_status=check.status if check else None,
        prior_verification_cause=check.cause if check else None,
    )


def _mark_qualitative_verified(claim, *, now: str):
    check = claim.extraction_check
    if check is None:
        return claim
    updated_check = check.model_copy(update={
        "status": "verified", "cause": "qualitative_evidence",
        "checked_at": now,
        "note": f"{check.note or ''} | accepted as grounded qualitative evidence".strip(" |"),
    })
    return claim.model_copy(update={"extraction_check": updated_check})


def _terminal_exclusion(claim, *, now: str):
    check = claim.extraction_check
    cause = check.cause if check else None
    if cause == "missing_supplement":
        disposition = "excluded_source_unavailable"
        reason = "required supplementary source is unavailable"
    elif cause == "insufficient_claim_content" or assess_claim_content(claim).disposition != "complete":
        disposition = "excluded_invalid_claim"
        reason = "record does not contain a complete study finding"
    else:
        disposition = "excluded_unsupported"
        reason = "reported finding remains unsupported by the available source"
    return claim.model_copy(update={
        "remediation": _remediation(
            claim, disposition, reason, now=now,
            method="bounded_verification_terminal_disposition"),
    })


def run_claim_remediation(store_dir: str | Path, *, verifier=None,
                          finalize_unresolved: bool = False,
                          dry_run: bool = False, now: str | None = None,
                          on_progress: Callable[[dict[str, Any]], None] | None = None,
                          ) -> dict[str, Any]:
    """Repair deterministic defects, reverify stale evidence, and close failures."""
    store = Path(store_dir)
    timestamp = now or _now()
    run_id = (f"claim-remediation-{timestamp.replace(':', '').replace('-', '')}-"
              f"{uuid4().hex[:8]}")
    audit = store / "_audit" / "claim-remediation" / f"{run_id}.json"
    claim_rows = [(path, read_node(path)) for path in
                  sorted((store / "claims").glob("c_*.json"))]
    claims = [claim for _, claim in claim_rows]
    before_assessments = classify_claims(claims)
    before_counts = workload_counts(before_assessments.values())
    studies = {
        path.stem: read_node(path)
        for path in sorted((store / "studies").glob("s_*.json"))
    }
    source_cache: dict[str, str | None] = {}
    actions = Counter()
    usage_totals = Counter()
    changed: list[tuple[Path, Any]] = []
    target_count = sum(
        assessment_for_claim(before_assessments, claim)["disposition"]
        == REMEDIATION_REQUIRED for claim in claims)
    processed = 0

    def checkpoint_progress(claim_id: str, outcome: str) -> None:
        """Persist a resumable receipt after every pipeline-owned claim."""
        event = {
            "run_id": run_id, "status": "running", "written_at": _now(),
            "dry_run": dry_run, "claims_targeted": target_count,
            "claims_processed": processed, "last_claim_id": claim_id,
            "last_outcome": outcome, "actions": dict(sorted(actions.items())),
        }
        if not dry_run:
            write_artifact(audit, event)
        if on_progress is not None:
            on_progress(event)

    if not dry_run:
        write_artifact(audit, {
            "run_id": run_id, "status": "running", "written_at": timestamp,
            "dry_run": False, "claims_targeted": target_count,
            "claims_processed": 0, "actions": {},
        })

    for path, original in claim_rows:
        if assessment_for_claim(before_assessments, original)["disposition"] != REMEDIATION_REQUIRED:
            changed.append((path, original))
            continue
        claim = original
        check = claim.extraction_check
        action_notes: list[str] = []

        if check and check.status == "verified" and check.cause == "supported":
            claim, repair_note = repair_supported_content(claim)
            if repair_note:
                action_notes.append(repair_note)
                actions["content_repaired"] += 1

        check = claim.extraction_check
        if (check and check.status == "unsupported"
                and check.cause == "qualitative_evidence"
                and assess_claim_content(claim).disposition == "complete"
                and any(span.valid and span.field == "finding" for span in claim.evidence)):
            claim = _mark_qualitative_verified(claim, now=timestamp)
            action_notes.append("accepted grounded qualitative evidence")
            actions["qualitative_verified"] += 1

        check = claim.extraction_check
        awaiting_reverification = bool(
            check and check.status == "unsupported"
            and verification_evidence_changed(claim)
            and verifier is None
        )
        if awaiting_reverification:
            actions["awaiting_reverification"] += 1
        if (verifier is not None and check and check.status == "unsupported"
                and verification_evidence_changed(claim)):
            study_id = claim.study_id
            if study_id not in source_cache:
                source_cache[study_id] = local_fulltext(
                    store / "fulltext", study_id, study=studies.get(study_id))
            source_text = source_cache[study_id]
            source_path = _indexed_path(store / "fulltext", study_id)
            input_reference = {
                "path": str(source_path) if source_path else None,
                "characters": len(source_text or ""),
                "evidence": [span.model_dump(mode="json") for span in claim.evidence],
                "remediation_policy": POLICY_VERSION,
            }
            claim, _mismatch, technical_failure = _verify_claim(
                claim, source_text, verifier, input_reference=input_reference)
            for call in ((claim.extraction_check.call_trace or [])
                         if claim.extraction_check else []):
                usage = call.get("usage") or {}
                if usage:
                    usage_totals["successful_api_calls"] += 1
                    usage_totals["prompt_tokens"] += usage.get("prompt_tokens") or 0
                    usage_totals["completion_tokens"] += usage.get("completion_tokens") or 0
                    usage_totals["total_tokens"] += usage.get("total_tokens") or 0
                    usage_totals["cost_usd"] += usage.get("cost") or 0
                usage_totals["latency_ms"] += call.get("latency_ms") or 0
            actions["reverified"] += 1
            if technical_failure:
                actions["reverification_technical_failure"] += 1
            elif claim.extraction_check and claim.extraction_check.status == "verified":
                actions["reverification_verified"] += 1
                claim, repair_note = repair_supported_content(claim)
                if repair_note:
                    action_notes.append(repair_note)
                    actions["content_repaired"] += 1
                action_notes.append("reverified after source-anchor repair")
            else:
                actions["reverification_not_verified"] += 1

        content = assess_claim_content(claim)
        claim = claim.model_copy(update={"content_assessment": content})
        check = claim.extraction_check
        resolved = bool(check and check.status == "verified"
                        and content.disposition == "complete")
        if resolved and (action_notes or original.remediation is not None):
            claim = claim.model_copy(update={
                "remediation": _remediation(
                    original, "repaired", "; ".join(action_notes) or "repaired",
                    now=timestamp, method="deterministic_repair_and_reverification"),
            })
        elif (finalize_unresolved and check and check.status == "unsupported"
              and not awaiting_reverification):
            claim = _terminal_exclusion(claim, now=timestamp)
            actions[claim.remediation.disposition] += 1
        elif finalize_unresolved and content.disposition != "complete":
            claim = claim.model_copy(update={
                "remediation": _remediation(
                    claim, "excluded_invalid_claim",
                    "record does not contain a complete study finding",
                    now=timestamp, method="minimum_content_terminal_disposition"),
            })
            actions["excluded_invalid_claim"] += 1
        changed.append((path, claim))
        processed += 1
        if not dry_run:
            # Each claim is an atomic checkpoint. If a later network call is
            # interrupted, a rerun skips terminally resolved claims and resumes
            # with the remaining remediation queue.
            write_node(claim, path)
        outcome = (claim.remediation.disposition if claim.remediation
                   else (claim.extraction_check.status
                         if claim.extraction_check else "pending"))
        checkpoint_progress(claim.claim_id, outcome)

    after_claims = [claim for _, claim in changed]
    after_assessments = classify_claims(after_claims)
    after_counts = workload_counts(after_assessments.values())
    result = {
        "policy_version": POLICY_VERSION,
        "run_id": run_id,
        "status": "complete",
        "written_at": timestamp,
        "dry_run": dry_run,
        "finalize_unresolved": finalize_unresolved,
        "claims_examined": len(claim_rows),
        "claims_targeted": target_count,
        "claims_processed": processed,
        "before": before_counts,
        "actions": dict(sorted(actions.items())),
        "usage": {
            "successful_api_calls": int(usage_totals["successful_api_calls"]),
            "prompt_tokens": int(usage_totals["prompt_tokens"]),
            "completion_tokens": int(usage_totals["completion_tokens"]),
            "total_tokens": int(usage_totals["total_tokens"]),
            "cost_usd": round(float(usage_totals["cost_usd"]), 6),
            "latency_seconds": round(float(usage_totals["latency_ms"]) / 1000, 3),
        },
        "after": after_counts,
    }
    if not dry_run:
        write_artifact(audit, result)
    return result
