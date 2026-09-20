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


STUDY_DESIGNS = [
    "target trial emulation",
    "new-user active-comparator cohort",
    "cohort (other)",
    "case-control",
    "self-controlled (SCCS / case-crossover)",
    "cross-sectional",
    "randomized controlled trial",
]

DATA_SOURCE_TYPES = [
    "administrative claims",
    "electronic health records (EHR)",
    "disease or clinical registry",
    "national health database",
    "survey or prospective cohort",
    "secondary analysis of trial data",
]

# Criteria are grouped by the PICO component they constrain; the bucket they
# sit in ("include"/"exclude") carries the direction, so the criterion text
# itself never repeats it as an "Include:"/"Exclude:" prefix.
CRITERIA_CATEGORIES = ["population", "intervention", "comparison", "outcome", "study_design"]

# One editable keyword row per query component (the Query drafts panel).
KEYWORD_COMPONENTS = ["population", "intervention", "comparator", "outcome",
                      "study_design", "data_source_type", "study_type"]

PUBLICATION_TYPES = {
    "rct": "randomized controlled trial (RCT)",
    "systematic_review": "systematic review",
    "meta_analysis": "meta-analysis",
}


def default_publication_types() -> dict:
    """No filter on any of the three by default - each is the user's explicit
    call ("any" | "include" | "exclude"), never a silent default."""
    return {key: "any" for key in PUBLICATION_TYPES}


def default_criteria() -> dict:
    return {cat: {"include": [], "exclude": []} for cat in CRITERIA_CATEGORIES}


@dataclass
class Protocol:
    research_objective: str
    population: str
    intervention: str
    comparator: str
    outcome: str
    study_design: list = field(default_factory=list)
    data_source_type: list = field(default_factory=list)
    study_year_period: str = ""
    study_type: str = ""
    publication_types: dict = field(default_factory=default_publication_types)
    keywords: dict = field(default_factory=dict)
    query_overrides: dict = field(default_factory=dict)
    criteria: dict = field(default_factory=default_criteria)
    inclusion: list = field(default_factory=list)
    exclusion: list = field(default_factory=list)
    scope_string: str = ""

    def __post_init__(self) -> None:
        # study_design was one free-text field before it split into a
        # study-design multi-select + its own data-source-type multi-select.
        if isinstance(self.study_design, str):
            self.study_design = [s.strip() for s in self.study_design.split(",") if s.strip()]
        if isinstance(self.data_source_type, str):
            self.data_source_type = [s.strip() for s in self.data_source_type.split(",") if s.strip()]
        # `criteria` is authoritative whenever it holds anything; the two flat
        # lists are what LE's ledger takes, so they're derived from it rather
        # than edited in parallel (a legacy protocol.json with only the flat
        # lists keeps them untouched).
        if any(self.criteria.get(cat, {}).get(d) for cat in self.criteria for d in ("include", "exclude")):
            self.inclusion = self._flatten("include")
            self.exclusion = self._flatten("exclude")

    def _flatten(self, direction: str) -> list:
        out = []
        for cat in CRITERIA_CATEGORIES:
            out.extend(self.criteria.get(cat, {}).get(direction, []))
        return out

    @classmethod
    def load(cls, path: str | Path) -> "Protocol":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(**data)

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")

    def publication_type_criteria(self) -> list[str]:
        """The RCT/systematic-review/meta-analysis choices rendered as screening
        criterion lines - at most one "Include:" line and one "Exclude:" line.
        This is how the choices survive persistence: LE's ledger has no field
        for them (same as study_year_period/study_type), so they have to be
        folded into inclusion/exclusion before `to_le_intent_json`."""
        chosen = self.publication_types or {}
        out = []
        for verb, choice in (("Include", "include"), ("Exclude", "exclude")):
            labels = [label for key, label in PUBLICATION_TYPES.items() if chosen.get(key) == choice]
            if labels:
                out.append(f"{verb}: {', '.join(labels)}")
        return out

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
            f"- Study design: {', '.join(self.study_design)}",
            f"- Data source type: {', '.join(self.data_source_type)}",
            f"- Study year period: {self.study_year_period}",
            f"- Study type: {self.study_type}",
            *[f"- Publication types — {line}" for line in self.publication_type_criteria()],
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
        no dedicated study_year_period/study_type/publication_types fields (see
        living_evidence/tools/state/ledger.py) - those are expected to already be
        folded into inclusion/exclusion/scope_string by the time this is called
        (`publication_type_criteria()` renders the publication-type half)."""
        return {
            "research_question": research_question or self.research_objective,
            "picos": {
                "population": self.population,
                "intervention": self.intervention,
                "comparator": self.comparator,
                "outcome": self.outcome,
                "study_design": ", ".join(self.study_design),
            },
            "inclusion": self.inclusion,
            "exclusion": self.exclusion,
            "scope_string": self.scope_string,
        }
