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

from living_evidence.agent.estimate_labeler import (
    PROMPT_VERSION, STUDY_PROMPT_VERSION, LabelerUnreachable,
)
from living_evidence.tools.claims.curation import active_claim_paths
from living_evidence.tools.cost.prices import PriceTable, price_table, token_cost
from living_evidence.tools.file_memory import shared_node
from living_evidence.tools.parallel import side_by_side
from living_evidence.tools.synthesis.direction import stated_orientation, wording_orientation
from living_evidence.tools.synthesis.labels import (
    EstimateLabel, LabelSource, StudyDesignLabel, inputs_sha256, label_inputs, read_label,
    read_study_label, write_label, write_study_label,
)
from living_evidence.tools.synthesis.measures import measure_family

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
        claim = shared_node(path)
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


def label_is_current(label: EstimateLabel | None, claim) -> bool:
    """True when the label was made from this claim's present fields by the
    present prompt; a label made for an earlier version of the finding is not."""
    return _is_current(label, inputs_sha256(label_inputs(claim)))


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


def _study_design_labels(store: Path, claims: list, bodies: dict[str, str | None],
                         study_labeler,
                         workers: int = 1) -> dict[str, int]:
    """For each study with a ratio finding whose own wording does not settle its
    direction, record which group the study's ratios are relative to: from the
    study's other findings when their wording settles it (free), otherwise from
    the abstract (two model calls). The synthesis uses this only for studies
    with a single comparison, and marks the result "from study design"."""
    by_study: dict[str, list] = {}
    for claim in claims:
        if claim.comparator is not None and measure_family(claim.finding.effect) != "other":
            by_study.setdefault(claim.study_id, []).append(claim)
    from_stated = from_abstract = failures = 0
    to_ask: list[tuple[str, str, list[str]]] = []
    for study_id, study_claims in sorted(by_study.items()):
        references: Counter[str] = Counter()
        unsettled = 0
        for claim in study_claims:
            label = read_label(store, claim.claim_id)
            stated = stated_orientation(claim.estimate_attributes.comparison_direction,
                                        claim.intervention.label, claim.comparator.label)
            orientation, conflict = wording_orientation(
                stated, label.orientation if label else None)
            if orientation == "as_listed":
                references[claim.comparator.label] += 1
            elif orientation == "reversed":
                references[claim.intervention.label] += 1
            elif not conflict:
                unsettled += 1
        if not unsettled:
            continue                      # every finding's own wording is enough
        existing = read_study_label(store, study_id)
        if references:
            write_study_label(store, StudyDesignLabel(
                study_id=study_id, stated_references=dict(references)))
            from_stated += 1
            continue
        arms = sorted({claim.intervention.label for claim in study_claims} |
                      {claim.comparator.label for claim in study_claims})
        abstract = bodies.get(study_id)
        already = (existing is not None and existing.source is not None and
                   existing.source.prompt_version == STUDY_PROMPT_VERSION)
        if already or study_labeler is None or not abstract:
            from_abstract += int(bool(existing and existing.model_reference))
            continue
        to_ask.append((study_id, abstract, arms))

    def read(item):
        try:
            return study_labeler.label(item[1], item[2])
        except LabelerUnreachable:
            return None

    with side_by_side(read, to_ask, workers) as answers:
        for (study_id, _abstract, _arms), answer in zip(to_ask, answers):
            if answer is None:
                failures += 1             # nothing written: the next run asks again
                continue
            reference, models = answer
            write_study_label(store, StudyDesignLabel(
                study_id=study_id, model_reference=reference,
                source=LabelSource(models=models, agreement="agreed" if reference else "none",
                                   prompt_version=STUDY_PROMPT_VERSION)))
            from_abstract += int(reference is not None)
    return {"from_stated_findings": from_stated, "from_abstract": from_abstract,
            "abstracts_read": len(to_ask), "abstract_failures": failures}


def run_labels(store_dir: str | Path, labeler, *, study_labeler=None,
               on_progress=None, workers: int = 1) -> dict[str, Any]:
    """Label every numeric finding that has no current label, then record each
    study's reference group where a finding's own wording leaves it open."""
    store = Path(store_dir)
    bodies = _study_bodies(store)
    claims = numeric_claims(store)
    labelled = unchanged = 0
    failed: list[str] = []
    agreement: Counter[str] = Counter()
    pending = []
    for claim in claims:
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
        pending.append((claim, inputs, digest, in_abstract, position))

    def ask(item):
        try:
            return labeler.label(item[1])
        except LabelerUnreachable:
            return None

    # The model calls run side by side; a cost stop raised in a worker surfaces
    # here, from the iterator. Files are written from this thread, in order.
    with side_by_side(ask, pending, workers) as answers:
        for index, (item, answer) in enumerate(zip(pending, answers), 1):
            claim, _inputs, digest, in_abstract, position = item
            if on_progress is not None:
                on_progress({"phase": "label", "i": index, "n": len(pending),
                             "item": claim.claim_id})
            if answer is None:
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
        "study_design": _study_design_labels(store, claims, bodies, study_labeler, workers),
    }
