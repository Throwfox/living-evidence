"""Read/write schema graph nodes as JSON files.

Each node (study, claim, trial, canonical_question) is one JSON object — the
Pydantic model dumped in full. JSON is the canonical store format: these are
machine-read graph nodes, not prose documents. Free text that used to live in a
Markdown body (a study's digest/abstract) is now the model's `body` field, so it
round-trips like any other field.
"""
from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel

from living_evidence.tools.schema.models import NODE_MODELS


def node_text(obj: BaseModel) -> str:
    """What the node's file holds."""
    data = obj.model_dump(mode="json")  # enums -> values, nested -> dicts
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def write_node(obj: BaseModel, path: str | Path, body: str | None = None) -> None:
    """Serialize a schema node to a .json file. `body`, if given, is stored on
    the object's `body` field (studies) before dumping."""
    if body is not None and "body" in type(obj).model_fields:
        obj = obj.model_copy(update={"body": body})
    target = Path(path)
    tmp = target.with_name(f".{target.name}.tmp")
    tmp.write_text(node_text(obj), encoding="utf-8")
    tmp.replace(target)


def read_node(path: str | Path) -> BaseModel:
    """Parse a .json node file back into its model, dispatching on node_type."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    node_type = data.get("node_type")
    model = NODE_MODELS.get(node_type)
    if model is None:
        raise ValueError(f"unknown node_type: {node_type!r} in {path}")
    return model.model_validate(data)


# Backward-compatible aliases (the on-disk format is JSON now, not Markdown).
write_md = write_node
read_md = read_node
