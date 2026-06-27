"""Structural validation beyond Pydantic: folder placement + id prefix."""
from __future__ import annotations

import json
from pathlib import Path

from pydantic import ValidationError

from living_evidence.tools.schema.models import NODE_MODELS

# node_type -> (expected store folder name(s), expected id field, id prefix)
# A tuple of names means any of those folders is acceptable.
_NODE_RULES = {
    "study": (("studies", "_queue", "_rejected"), "study_id", "s_"),
    "claim": ("claims", "claim_id", "c_"),
    "canonical_question": ("questions", "question_id", "q_"),
    "trial": ("trials", "trial_id", "t_"),
}


def validate_file(path: str | Path) -> list[str]:
    """Return a list of error strings; empty list means valid."""
    path = Path(path)
    errors: list[str] = []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return [f"invalid JSON: {exc}"]
    if not isinstance(data, dict):
        return ["invalid node: top-level JSON is not an object"]
    node_type = data.get("node_type")

    model = NODE_MODELS.get(node_type)
    if model is None:
        return [f"unknown node_type: {node_type!r}"]

    rule = _NODE_RULES.get(node_type)
    if rule is None:
        # NODE_MODELS knows this type but _NODE_RULES doesn't — registries drifted.
        return [f"no validation rule for node_type: {node_type!r}"]
    folder, id_field, prefix = rule

    try:
        obj = model.model_validate(data)
    except ValidationError as exc:
        return [f"schema invalid: {exc.error_count()} error(s): {exc.errors()[0]['msg']}"]

    node_id = getattr(obj, id_field)
    if not node_id.startswith(prefix):
        errors.append(f"id prefix: {id_field}={node_id!r} should start with {prefix!r}")

    valid_folders = folder if isinstance(folder, tuple) else (folder,)
    if path.parent.name not in valid_folders:
        folders_str = " or ".join(f"{f}/" for f in valid_folders)
        errors.append(f"folder: {node_type} file should live in {folders_str}, found in {path.parent.name}/")

    return errors
