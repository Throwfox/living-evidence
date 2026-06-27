"""Curated hybrid vocabulary store for canonical coding.

One JSON file per dimension under the repo's vocab/ dir, each a list of
VocabEntry objects. The loader gives cheap exact/synonym matching (the pre-filter
before any LLM call), open-world provisional additions, and save-back.
"""
from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, Field

VOCAB_ROOT = Path(__file__).resolve().parents[4] / "vocab"


class VocabEntry(BaseModel):
    code: str
    label: str
    definition: str | None = None
    synonyms: list[str] = Field(default_factory=list)
    crosswalk: dict[str, str | None] = Field(default_factory=dict)
    composite: list[str] = Field(default_factory=list)
    broader: list[str] = Field(default_factory=list)
    narrower: list[str] = Field(default_factory=list)
    status: str = "provisional"


class Vocab:
    def __init__(self, dimension: str, path: Path, entries: dict[str, VocabEntry]):
        self.dimension = dimension
        self.path = path
        self.entries = entries

    @classmethod
    def load(cls, dimension: str, root: Path | None = None) -> "Vocab":
        root = Path(root) if root is not None else VOCAB_ROOT
        path = root / f"{dimension}.json"
        entries: dict[str, VocabEntry] = {}
        if path.exists():
            for raw in json.loads(path.read_text(encoding="utf-8")):
                e = VocabEntry(**raw)
                entries[e.code] = e
        return cls(dimension, path, entries)

    def codes(self) -> set[str]:
        return set(self.entries)

    def match(self, label: str) -> VocabEntry | None:
        if not label:
            return None
        norm = label.strip().lower()
        for e in self.entries.values():
            if e.label.strip().lower() == norm:
                return e
            if any(s.strip().lower() == norm for s in e.synonyms):
                return e
        return None

    def add_provisional(self, entry: VocabEntry) -> None:
        entry.status = entry.status or "provisional"
        self.entries[entry.code] = entry

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = [e.model_dump() for e in self.entries.values()]
        self.path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                             encoding="utf-8")
