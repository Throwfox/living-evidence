"""Unified Protocol schema - the union of standalone mode's pico.md and
structured-backend mode's LE `intent --from` JSON.

Both modes now collect the same fields during the Protocol phase: research
objective, PICOS, study year period, study type, inclusion/exclusion
criteria, and a scope string. Structured-backend mode persists it through
LE's own tested Picos/Protocol schema (living_evidence/tools/state/ledger.py),
which has no dedicated year/study-type fields - those get folded into
inclusion/exclusion/scope_string before calling `to_le_intent_json`, since
this skill does not modify LE's tested schema. Standalone mode persists this
exact shape directly as protocol.json.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path


def default_year_period(years: int = 5) -> str:
    """e.g. '2022-2026' for the most recent `years` calendar years, inclusive."""
    end = datetime.now().year
    start = end - years + 1
    return f"{start}-{end}"


@dataclass
class Protocol:
    research_objective: str
    population: str
    intervention: str
    comparator: str
    outcome: str
    study_design: str = ""
    study_year_period: str = ""
    study_type: str = ""
    inclusion: list = field(default_factory=list)
    exclusion: list = field(default_factory=list)
    scope_string: str = ""

    @classmethod
    def load(cls, path: str | Path) -> "Protocol":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(**data)

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")

    def to_markdown(self, slug: str, resource_paths: list[str]) -> str:
        """Render the human-readable pico.md shown/confirmed with the user."""
        lines = [
            f"# PICO — {slug}",
            "",
            f"- Research objective: {self.research_objective}",
            f"- P: {self.population}",
            f"- I: {self.intervention}",
            f"- C: {self.comparator}",
            f"- O: {self.outcome}",
            f"- Study design / data source type: {self.study_design}",
            f"- Study year period: {self.study_year_period}",
            f"- Study type: {self.study_type}",
            "",
            "## Inclusion criteria",
            *[f"{i + 1}. {c}" for i, c in enumerate(self.inclusion)],
            "",
            "## Exclusion criteria",
            *[f"{i + 1}. {c}" for i, c in enumerate(self.exclusion)],
            "",
            f"Scope: {self.scope_string}",
            "",
            f"Resource paths: {', '.join(resource_paths)}",
        ]
        return "\n".join(lines)

    def to_le_intent_json(self, research_question: str | None = None) -> dict:
        """Shape accepted by LE's own `intent --from` schema. LE's Picos model has
        no dedicated study_year_period/study_type fields (see
        living_evidence/tools/state/ledger.py) - those are expected to already be
        folded into inclusion/exclusion/scope_string by the time this is called."""
        return {
            "research_question": research_question or self.research_objective,
            "picos": {
                "population": self.population,
                "intervention": self.intervention,
                "comparator": self.comparator,
                "outcome": self.outcome,
                "study_design": self.study_design,
            },
            "inclusion": self.inclusion,
            "exclusion": self.exclusion,
            "scope_string": self.scope_string,
        }
