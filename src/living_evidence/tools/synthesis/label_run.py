"""The label pass: give every numeric finding an EstimateLabel.

Model labels (analysis type, adjustment, population scope, called primary,
orientation) are made once per finding and reused until the finding's own
fields change. Two facts need no model and are refreshed on every run: whether
the finding is reported in the study's abstract, and where in the paper it
first appears.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from living_evidence.agent.estimate_labeler import PROMPT_VERSION, LabelerUnreachable
from living_evidence.tools.claims.curation import active_claim_paths
from living_evidence.tools.cost.prices import PriceTable, price_table, token_cost
from living_evidence.tools.schema.mdio import read_node
from living_evidence.tools.synthesis.labels import (
    EstimateLabel, LabelSource, inputs_sha256, label_inputs, read_label, write_label,
)

# For the dry-run estimate: tokens per call (prompt, completion) and how often
# the two reviewers are expected to differ. Rough; the real cost is metered.
_REVIEW_TOKENS = (900, 200)
_JUDGE_TOKENS = (1100, 200)
_JUDGE_RATE = 0.35
_HIGH_FACTOR = 1.5

_NUMBER = re.compile(r"\d+(?:\.\d+)?")


def numeric_claims(store_dir: str | Path) -> list:
    """Active claims that report a number: the ones an estimate label applies to."""
    claims = []
    for path in active_claim_paths(store_dir):
        claim = read_node(path)
        if claim.finding is not None and claim.finding.value is not None:
            claims.append(claim)
    return claims


def _numbers(text: str) -> list[float]:
    # Journals often print decimals with a middle dot.
    return [float(token) for token in _NUMBER.findall(text.replace("·", ".").replace(",", " "))]


def _mentions(numbers: list[float], value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return any(abs(number - float(value)) < 0.005 for number in numbers)


def abstract_reports(body: str | None, finding) -> bool | None:
    """Is this finding's number reported in the study's abstract?

    True when the abstract contains the value and, if the finding has an
    interval, at least one of its bounds too (a bare value such as 1.0 would
    otherwise match by chance). None when there is no abstract or no number.
    """
    if not body or not body.strip() or finding is None or finding.value is None:
        return None
    numbers = _numbers(body)
    if not _mentions(numbers, finding.value):
        return False
    interval = finding.ci if isinstance(finding.ci, (list, tuple)) else None
    if interval:
        return any(_mentions(numbers, bound) for bound in interval)
    return True


def evidence_position(claim) -> int | None:
    """Where the finding is first quoted in the paper (character offset), if recorded."""
    starts = [span.start_char for span in claim.evidence
              if span.field == "finding" and span.start_char is not None]
    return min(starts) if starts else None


def _study_bodies(store: Path) -> dict[str, str | None]:
    bodies: dict[str, str | None] = {}
    for path in (store / "studies").glob("s_*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        bodies[str(data.get("study_id") or path.stem)] = data.get("body")
    return bodies


def _is_current(existing: EstimateLabel | None, digest: str) -> bool:
    return (existing is not None and existing.inputs_sha256 == digest and
            existing.source.prompt_version == PROMPT_VERSION)


def plan_labels(store_dir: str | Path, labeler, *,
                prices: PriceTable | None = None) -> dict[str, Any]:
    """Dry run: what the label pass would do and roughly what it would cost.
    Reads only; calls no model."""
    store = Path(store_dir)
    prices = price_table(None) if prices is None else prices
    claims = numeric_claims(store)
    to_label = already = reviewer_calls = 0
    for claim in claims:
        inputs = label_inputs(claim)
        if _is_current(read_label(store, claim.claim_id), inputs_sha256(inputs)):
            already += 1
            continue
        to_label += 1
        reviewer_calls += int(labeler.uncached_calls(inputs))
    judge_calls = round(to_label * _JUDGE_RATE)
    expected = 0.0
    unpriced: set[str] = set()
    per_model = reviewer_calls / 2
    for model, calls, tokens in (
            (getattr(labeler, "model_a", None), per_model, _REVIEW_TOKENS),
            (getattr(labeler, "model_b", None), per_model, _REVIEW_TOKENS),
            (getattr(labeler, "judge_model", None), judge_calls, _JUDGE_TOKENS)):
        if not calls:
            continue
        cost = token_cost(model, tokens[0] * calls, tokens[1] * calls, prices)
        if cost is None:
            unpriced.add(str(model))
        else:
            expected += cost
    report: dict[str, Any] = {
        "dry_run": True,
        "numeric_claims": len(claims),
        "already_labelled": already,
        "to_label": to_label,
        "planned_calls": {"reviewer": reviewer_calls, "judge_estimated": judge_calls},
        # Four decimals: a label call costs a fraction of a cent.
        "estimated_cost_usd": {"expected": round(expected, 4),
                               "high": round(expected * _HIGH_FACTOR, 4)},
    }
    if unpriced:
        report["unpriced_models"] = sorted(unpriced)
    return report


def run_labels(store_dir: str | Path, labeler, *, on_progress=None) -> dict[str, Any]:
    """Label every numeric finding that has no current label."""
    store = Path(store_dir)
    bodies = _study_bodies(store)
    claims = numeric_claims(store)
    labelled = unchanged = 0
    failed: list[str] = []
    agreement: Counter[str] = Counter()
    for index, claim in enumerate(claims, 1):
        if on_progress is not None:
            on_progress({"phase": "label", "i": index, "n": len(claims), "item": claim.claim_id})
        inputs = label_inputs(claim)
        digest = inputs_sha256(inputs)
        in_abstract = abstract_reports(bodies.get(claim.study_id), claim.finding)
        position = evidence_position(claim)
        existing = read_label(store, claim.claim_id)
        if _is_current(existing, digest):
            unchanged += 1
            if (existing.in_abstract, existing.position) != (in_abstract, position):
                write_label(store, existing.model_copy(update={
                    "in_abstract": in_abstract, "position": position}))
            continue
        try:
            answer = labeler.label(inputs)
        except LabelerUnreachable:
            failed.append(claim.claim_id)
            continue
        write_label(store, EstimateLabel(
            claim_id=claim.claim_id, study_id=claim.study_id,
            analysis_type=answer.analysis_type, adjustment=answer.adjustment,
            population_scope=answer.population_scope, author_primary=answer.author_primary,
            orientation=answer.orientation, in_abstract=in_abstract, position=position,
            source=LabelSource(models=list(answer.models), judge=answer.judge,
                               agreement=answer.agreement, prompt_version=PROMPT_VERSION),
            inputs_sha256=digest))
        labelled += 1
        agreement[answer.agreement] += 1
    return {
        "numeric_claims": len(claims),
        "labelled": labelled,
        "unchanged": unchanged,
        "failed": failed,
        "agreement": dict(agreement),
    }
