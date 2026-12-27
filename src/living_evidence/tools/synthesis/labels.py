"""Estimate labels: what kind of analysis a reported estimate comes from.

A study usually reports several estimates for one question. To choose the one
it contributes, the synthesis needs to know, for each estimate, whether it is
the main analysis, how fully it is adjusted, and which way round the ratio is.
The extraction records these only as free text, so a model pass labels them
(`label_run`). Labels are stored one file per claim in `estimate_labels/`,
beside the claims and keyed by claim id, with `reviewed: false` so a later
review can confirm or correct them. They never change the claim itself.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from living_evidence.tools.file_memory import remembered

LABELS_DIR = "estimate_labels"

AnalysisType = Literal["main", "sensitivity", "subgroup", "unclear"]
Adjustment = Literal["unadjusted", "partly_adjusted", "fully_adjusted", "unclear"]
PopulationScope = Literal["whole", "subgroup", "unclear"]
# as_listed: the ratio is the claim's intervention relative to its comparator.
Orientation = Literal["as_listed", "reversed", "unclear"]


class LabelSource(BaseModel):
    models: list[str] = Field(default_factory=list)
    judge: str | None = None
    agreement: str                # agreed | judged | single | unresolved
    prompt_version: str


class EstimateLabel(BaseModel):
    claim_id: str
    study_id: str
    analysis_type: AnalysisType = "unclear"
    adjustment: Adjustment = "unclear"
    population_scope: PopulationScope = "unclear"
    author_primary: bool | None = None       # the authors call it primary or main
    orientation: Orientation = "unclear"
    in_abstract: bool | None = None          # read from stored text, no model
    position: int | None = None              # where the finding first appears in the paper
    source: LabelSource
    inputs_sha256: str                       # the fields the model labels were made from
    reviewed: bool = False


class StudyDesignLabel(BaseModel):
    """What a study says about which group its ratios are relative to.

    Used only as a fallback, for a finding that states no comparison in a study
    with a single comparison; the direction it gives is marked "from study
    design". Reference groups are recorded as the arm's own label, so they can
    be matched to coded classes later.
    """
    study_id: str
    # Reference arm in the study's findings whose own wording settles it -> how many.
    stated_references: dict[str, int] = Field(default_factory=dict)
    # Reference arm read from the abstract, when no finding settles it.
    model_reference: str | None = None
    source: LabelSource | None = None
    reviewed: bool = False


def label_inputs(claim) -> dict[str, Any]:
    """The extracted fields a label is made from. Deliberately excludes ids, so
    the same finding extracted again keeps its label."""
    finding = claim.finding
    attributes = claim.estimate_attributes
    estimand = claim.estimand
    rwe = claim.rwe
    return {
        "population": claim.population.label,
        "intervention": claim.intervention.label,
        "comparator": claim.comparator.label if claim.comparator else None,
        "outcome": claim.outcome.label,
        "outcome_is_primary": claim.outcome.is_primary,
        "effect": finding.effect if finding else None,
        "value": finding.value if finding else None,
        "interval": finding.ci if finding else None,
        "quote": finding.quote if finding else None,
        "analysis_label": attributes.analysis_id,
        "analysis_population": attributes.analysis_population,
        "estimator": attributes.estimator,
        "stated_comparison": attributes.comparison_direction,
        "time_frame": attributes.time_frame,
        "causal_contrast": estimand.causal_contrast if estimand else None,
        "estimand_population": estimand.analysis_population if estimand else None,
        "adjustment_method": rwe.confounding_adjustment_method if rwe else None,
        "confounders": len(rwe.confounders) if rwe else 0,
    }


def inputs_sha256(inputs: dict[str, Any]) -> str:
    blob = json.dumps(inputs, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def labels_dir(store_dir: str | Path) -> Path:
    return Path(store_dir) / LABELS_DIR


def read_label(store_dir: str | Path, claim_id: str) -> EstimateLabel | None:
    """The stored label, or None when there is none or the file is unreadable."""
    path = labels_dir(store_dir) / f"{claim_id}.json"
    try:
        return remembered(path, lambda p: EstimateLabel.model_validate_json(
            p.read_text(encoding="utf-8")), "label")
    except (OSError, ValueError, ValidationError):
        return None


def write_label(store_dir: str | Path, label: EstimateLabel) -> Path:
    directory = labels_dir(store_dir)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{label.claim_id}.json"
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(label.model_dump_json(indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return path


def study_labels_dir(store_dir: str | Path) -> Path:
    return labels_dir(store_dir) / "_studies"


def read_study_label(store_dir: str | Path, study_id: str) -> StudyDesignLabel | None:
    path = study_labels_dir(store_dir) / f"{study_id}.json"
    try:
        return StudyDesignLabel.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, ValidationError):
        return None


def write_study_label(store_dir: str | Path, label: StudyDesignLabel) -> Path:
    directory = study_labels_dir(store_dir)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{label.study_id}.json"
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(label.model_dump_json(indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return path


def correct_label(store_dir: str | Path, claim_id: str, **corrections: str | None) -> EstimateLabel:
    """A person's correction of an estimate's label. It lasts until the finding itself changes,
    when the estimate is classified again."""
    changes = {name: value for name, value in corrections.items() if value is not None}
    if not changes:
        raise ValueError("say what to correct")
    label = read_label(store_dir, claim_id) if claim_id.replace("_", "").isalnum() else None
    if label is None:
        raise ValueError(f"{claim_id} has not been classified in this project")
    label = EstimateLabel.model_validate({**label.model_dump(), **changes, "reviewed": True})
    write_label(store_dir, label)
    return label
