"""Standard-vocabulary codes for one claim: what the coding step produces.

One file per claim in `standard_codes/`, beside the claims and keyed by claim
id. The claim's own `code` and `code_status` fields are not touched.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from living_evidence.tools.file_memory import remembered

CODES_DIR = "standard_codes"


class CodedFacet(BaseModel):
    label: str = ""
    concept_ids: list[int] = Field(default_factory=list)
    # For an arm defined by NOT taking a drug, or a population defined by NOT
    # having a condition: the concepts are what is absent.
    negated: bool = False
    # condition | drug | drug_class | procedure | non_use | placebo | usual_care |
    # composite | unspecified
    concept_type: str = "unspecified"
    composite: str | None = None          # key of a profile composite the label matches
    negative_control: bool = False
    status: str = "uncoded"               # coded | uncoded
    source: str = "label"                 # label | context | study | rule | person
    # What the coder answered for the label: coded | unspecified | none_fits |
    # failed | disagreed (None when a rule decided).
    coder_status: str | None = None


class StandardCodes(BaseModel):
    claim_id: str
    study_id: str
    population: CodedFacet
    intervention: CodedFacet
    comparator: CodedFacet | None = None
    outcome: CodedFacet
    vocabulary_release: str | None = None
    coder: dict[str, Any] = Field(default_factory=dict)
    reviewed: bool = False


def codes_dir(store_dir: str | Path) -> Path:
    return Path(store_dir) / CODES_DIR


def read_codes(store_dir: str | Path, claim_id: str) -> StandardCodes | None:
    path = codes_dir(store_dir) / f"{claim_id}.json"
    try:
        return remembered(path, lambda p: StandardCodes.model_validate_json(
            p.read_text(encoding="utf-8")), "codes")
    except (OSError, ValueError, ValidationError):
        return None


def write_codes(store_dir: str | Path, codes: StandardCodes) -> Path:
    directory = codes_dir(store_dir)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{codes.claim_id}.json"
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(codes.model_dump_json(indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return path
