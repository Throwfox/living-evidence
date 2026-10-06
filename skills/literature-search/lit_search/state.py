"""Shape and I/O for literature-search's standalone-mode state files.

Mirrors the exact schema documented in SKILL.md's "Confirm before persisting"
section, so files this module writes are the same files tte-paper-search's
Phase 5+ (or any other downstream reader) already expects.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

PHASE_COUNT_KEYS = (
    "retrieved", "deduped", "auto_include", "auto_exclude",
    "human_reviewed", "included", "snowball_new",
)


@dataclass
class SearchState:
    slug: str
    base_folder: str
    current_phase: int = 1
    resource_paths: list = field(default_factory=list)
    wos_session: dict = field(default_factory=lambda: {"authenticated": False})
    wos_config: dict = field(default_factory=lambda: {"api_key_present": False})
    embase_config: dict = field(default_factory=lambda: {
        "api_key_present": False, "insttoken_present": False,
    })
    queries_by_source: dict = field(default_factory=dict)
    queries: list = field(default_factory=list)
    refined_include_keywords: list = field(default_factory=list)
    refined_exclude_keywords: list = field(default_factory=list)
    phase_counts: dict = field(default_factory=lambda: {k: 0 for k in PHASE_COUNT_KEYS})
    retrieved_by_source: dict = field(default_factory=dict)

    @classmethod
    def load(cls, path: str | Path) -> "SearchState":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")


def load_screening_results(path: str | Path) -> list[dict[str, Any]]:
    p = Path(path)
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def seen_paper_ids(path: str | Path) -> set[str]:
    return {r["paper_id"] for r in load_screening_results(path)}


def append_screening_result(path: str | Path, record: dict[str, Any]) -> None:
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")


def rewrite_screening_results(path: str | Path, records: list[dict[str, Any]]) -> None:
    Path(path).write_text(
        "\n".join(json.dumps(r) for r in records) + ("\n" if records else ""),
        encoding="utf-8",
    )
