"""Curated hybrid vocabulary store for canonical coding.

One JSON file per dimension under the repo's vocab/ dir, each a list of
VocabEntry objects. The loader gives cheap exact/synonym matching (the pre-filter
before any LLM call), open-world provisional additions, and save-back.
"""
from __future__ import annotations

import json
import os
import re
import unicodedata
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

MANIFEST_FILE = ".vocab-manifest.json"


def discover_vocab_root() -> Path:
    """Locate the active shared vocabulary in source and deployed installs.

    A wheel/site-packages install does not necessarily contain the repository's
    versioned ``vocab`` directory.  Production services normally run from the
    application checkout, while operators can pin an explicit directory with
    ``LIVING_EVIDENCE_VOCAB_ROOT``.
    """
    configured = os.environ.get("LIVING_EVIDENCE_VOCAB_ROOT")
    candidates = [
        Path(configured).expanduser() if configured else None,
        Path(__file__).resolve().parents[4] / "vocab",
        Path.cwd() / "vocab",
    ]
    for candidate in candidates:
        if candidate is None:
            continue
        try:
            available = ((candidate / MANIFEST_FILE).is_file()
                         or any((candidate / f"{dimension}.json").is_file()
                                for dimension in (
                                    "populations", "interventions", "comparators",
                                    "outcomes", "data_sources", "confounders")))
        except OSError:
            available = False
        if available:
            return candidate.resolve()
    # Preserve the source-checkout location in error/audit output when no
    # vocabulary has been installed yet.
    return (Path(__file__).resolve().parents[4] / "vocab").resolve()


VOCAB_ROOT = discover_vocab_root()

_DASHES = str.maketrans({"‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "―": "-"})
_APOSTROPHES = str.maketrans({"‘": "'", "’": "'", "‚": "'", "‛": "'", "＇": "'"})


def normalize_alias(value: str | None) -> str:
    """Conservative, deterministic alias normalization approved for Normalize.

    Deliberately does not stem, alter plurals, expand acronyms, remove words, or
    drop punctuation.  Ambiguous aliases are handled by ``Vocab.match`` as a
    miss rather than guessed.
    """
    text = unicodedata.normalize("NFKC", value or "")
    text = text.translate(_DASHES).translate(_APOSTROPHES)
    return re.sub(r"\s+", " ", text.strip()).casefold()


def _read_manifest(root: Path) -> dict[str, Any] | None:
    path = root / MANIFEST_FILE
    if not path.exists():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def dimension_path(root: Path, dimension: str) -> Path:
    """Resolve one dimension through the atomically-switched active manifest."""
    manifest = _read_manifest(root)
    release = (manifest or {}).get("release_dir")
    dimensions = (manifest or {}).get("dimensions") or []
    if isinstance(release, str) and dimension in dimensions:
        candidate = root / release / f"{dimension}.json"
        if candidate.exists():
            return candidate
    return root / f"{dimension}.json"


class VocabEntry(BaseModel):
    code: str
    label: str
    concept_id: str | None = None
    definition: str | None = None
    synonyms: list[str] = Field(default_factory=list)
    crosswalk: dict[str, str | None] = Field(default_factory=dict)
    composite: list[str] = Field(default_factory=list)
    broader: list[str] = Field(default_factory=list)
    narrower: list[str] = Field(default_factory=list)
    status: str = "provisional"
    allowed_roles: list[str] = Field(default_factory=list)
    context_qualifiers: dict[str, str] = Field(default_factory=dict)


class Vocab:
    def __init__(self, dimension: str, path: Path | None,
                 entries: dict[str, VocabEntry], *, read_only: bool = False):
        self.dimension = dimension
        self.path = path
        self.entries = entries
        self.read_only = read_only

    @classmethod
    def load(cls, dimension: str, root: Path | None = None, *,
             read_only: bool = False) -> "Vocab":
        root = Path(root) if root is not None else VOCAB_ROOT
        path = dimension_path(root, dimension)
        entries: dict[str, VocabEntry] = {}
        if path.exists():
            for raw in json.loads(path.read_text(encoding="utf-8")):
                e = VocabEntry(**raw)
                entries[e.code] = e
        return cls(dimension, path, entries, read_only=read_only)

    def codes(self) -> set[str]:
        return set(self.entries)

    def match(self, label: str) -> VocabEntry | None:
        if not label:
            return None
        norm = normalize_alias(label)
        matches: dict[str, VocabEntry] = {}
        for e in self.entries.values():
            if normalize_alias(e.label) == norm or any(
                    normalize_alias(s) == norm for s in e.synonyms):
                matches[e.code] = e
        # An ambiguous deterministic alias is not a safe deterministic match.
        return next(iter(matches.values())) if len(matches) == 1 else None

    def alias_matches(self, value: str) -> list[VocabEntry]:
        norm = normalize_alias(value)
        return [e for e in self.entries.values()
                if normalize_alias(e.label) == norm or any(
                    normalize_alias(s) == norm for s in e.synonyms)]

    def add_provisional(self, entry: VocabEntry) -> None:
        if self.read_only:
            raise RuntimeError("frozen vocabulary cannot accept provisional entries")
        entry.status = entry.status or "provisional"
        self.entries[entry.code] = entry

    def save(self) -> None:
        if self.read_only:
            raise RuntimeError("frozen vocabulary cannot be saved")
        if self.path is None:
            raise RuntimeError("vocabulary has no writable path")
        if ".releases" in self.path.parts:
            raise RuntimeError(
                "active vocabulary releases are immutable; publish a versioned delta")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = [e.model_dump() for e in self.entries.values()]
        tmp = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                       encoding="utf-8")
        tmp.replace(self.path)
