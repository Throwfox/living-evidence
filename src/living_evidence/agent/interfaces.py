"""Swappable intelligence-step contracts.

Each step is one bounded LLM call -> structured output. Sequencing lives in
deterministic glue (tools/), not here. Backends (Claude Code now; OpenRouter /
pi later) implement this Protocol; finer step granularity = cheaper swap.
"""
from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class IntelligenceAgent(Protocol):
    def classify(self, study_text: str) -> str:
        """Return a study_type taxonomy code."""
        ...

    def extract(self, text: str, frame: str, schema: dict[str, Any]) -> dict[str, Any]:
        """Extract tier fields for the given frame against a structured-output schema."""
        ...

    def propose_facet_label(self, facet_text: str) -> str:
        """Propose a normalized facet label (validated against an ontology downstream)."""
        ...

    def judge(self, field: Any, quote: str) -> dict[str, Any]:
        """Return a confidence/in-scope/flag verdict for an extracted field."""
        ...

    def refine_picos(self, picos: dict[str, Any], research_question: str,
                     field: str | None = None) -> dict[str, Any]:
        """Return {clarifying_questions: [...], options: {facet: [{wording, reasoning}, ...]}}
        to sharpen a vague PICOS. When `field` is given, scope the call to that
        component alone. Raise RefineUnreachable on failure (fail-open)."""
        ...


class NotImplementedAgent:
    """Placeholder backend for P0. Every step raises NotImplementedError."""

    def classify(self, study_text: str) -> str:
        raise NotImplementedError("classify: implement in agent/<backend>/ (P2+)")

    def extract(self, text: str, frame: str, schema: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError("extract: implement in agent/<backend>/ (P2+)")

    def propose_facet_label(self, facet_text: str) -> str:
        raise NotImplementedError("propose_facet_label: implement in agent/<backend>/ (P3+)")

    def judge(self, field: Any, quote: str) -> dict[str, Any]:
        raise NotImplementedError("judge: implement in agent/<backend>/ (P2+)")

    def refine_picos(self, picos: dict[str, Any], research_question: str,
                     field: str | None = None) -> dict[str, Any]:
        raise NotImplementedError("refine_picos: implement in agent/<backend>/")
