"""Relevance judging for FIND results. Pluggable, fail-OPEN.

The pipeline judges each deduped study against the search query + scope and
drops off-topic hits before the citation gate. The real LLM backend lives in
`agent/`; `tools/` only sees this Protocol. Unlike the citation gate, judging is
fail-OPEN: when the judge is unreachable the study is KEPT and marked unjudged,
so an LLM outage never silently discards real evidence.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, Field

from living_evidence.tools.schema.models import Relevance


class ScreeningProtocol(BaseModel):
    """The full screening intent the judge screens against — the single object
    that carries intent across the tools -> agent boundary.

    It mirrors the persisted state.json protocol so that NO field is dropped by
    hand-copying when intent flows from the skill to the judges. `render()` is
    the one place that turns intent into judge-visible text; `label` is the
    concise summary recorded as `judged_against` (so study records don't bloat
    with the full render).
    """

    research_question: str = ""
    population: str | None = None
    intervention: str | None = None
    comparator: str | None = None
    outcome: str | None = None
    study_design: str | None = None
    inclusion: list[str] = Field(default_factory=list)
    exclusion: list[str] = Field(default_factory=list)
    design_exclusions: list[str] = Field(default_factory=list)
    scope_string: str = ""

    @property
    def label(self) -> str:
        """Concise identifier recorded on each verdict (judged_against)."""
        return self.scope_string or self.research_question

    def render(self) -> str:
        """Deterministic, fully-labeled screening protocol for the judge prompt.

        Every populated field appears exactly once. Adding a field to the
        protocol means adding it here — the single chokepoint that prevents the
        silent-drop failure mode.
        """
        parts: list[str] = []
        if self.research_question:
            parts.append(f"Research question: {self.research_question}")
        picos = [
            ("Population", self.population),
            ("Intervention", self.intervention),
            ("Comparator", self.comparator),
            ("Outcome", self.outcome),
            ("Study design", self.study_design),
        ]
        picos_lines = [f"- {label}: {val}" for label, val in picos if val]
        if picos_lines:
            parts.append("PICOS:\n" + "\n".join(picos_lines))
        if self.inclusion:
            parts.append(
                "Inclusion criteria:\n"
                + "\n".join(f"{i}. {c}" for i, c in enumerate(self.inclusion, 1))
            )
        if self.exclusion:
            parts.append(
                "Exclusion criteria:\n"
                + "\n".join(f"{i}. {c}" for i, c in enumerate(self.exclusion, 1))
            )
        if self.design_exclusions:
            parts.append(
                "Design-exclusion policy (study classes/designs screened out by the "
                "pipeline after your classification):\n"
                + "\n".join(f"- {d}" for d in sorted(self.design_exclusions))
            )
        if self.scope_string:
            parts.append(f"Scope summary: {self.scope_string}")
        return "\n\n".join(parts)


def coerce_protocol(scope: "ScreeningProtocol | str | None") -> ScreeningProtocol | None:
    """Normalize a judge's `scope` argument into a ScreeningProtocol.

    Accepts a ScreeningProtocol (rich path), a plain string (legacy/`--scope`
    path — treated as the scope summary), or None.
    """
    if scope is None:
        return None
    if isinstance(scope, ScreeningProtocol):
        return scope
    return ScreeningProtocol(scope_string=scope)


class JudgeUnreachable(RuntimeError):
    """Raised when the relevance judge cannot be reached (fail-open trigger)."""


@runtime_checkable
class RelevanceJudge(Protocol):
    def judge(self, query: str, scope: "ScreeningProtocol | str | None",
              title: str | None, abstract: str | None) -> Relevance:
        """Return a Relevance verdict. `scope` is the screening intent — a
        ScreeningProtocol (preferred), a plain scope string, or None. Raise
        JudgeUnreachable if the judge is down."""
        ...


class FakeJudge:
    """Test judge backed by a fixed {title: Relevance} map."""

    def __init__(self, verdicts: Mapping[str, Relevance], default_relevant: bool = True):
        self._verdicts = dict(verdicts)
        self._default_relevant = default_relevant

    def judge(self, query: str, scope: "ScreeningProtocol | str | None",
              title: str | None, abstract: str | None) -> Relevance:
        if title is not None and title in self._verdicts:
            return self._verdicts[title]
        proto = coerce_protocol(scope)
        return Relevance(relevant=self._default_relevant, confidence=1.0,
                         reason="fake-default",
                         judged_against=(proto.label if proto else query))


def _is_blank_verdict(r: Relevance) -> bool:
    # No information beyond the boolean (e.g. a bare Relevance(relevant=True)).
    return (not r.reason and r.confidence is None and not r.decision_trace
            and not r.flags and not r.unconfirmed_fields
            and r.study_class is None and r.study_design is None
            and r.backend is None and r.model is None and r.prompt_version is None)


def mark_excluded(prior: Relevance | None, matched: str, scope_label: str,
                  via: str | None = None) -> Relevance:
    """Relevance for a design-class rejection that KEEPS whatever the judge said.

    Without a prior verdict the reason is exactly the legacy
    ``excluded by study class: <matched>`` (tests/consumers match on it). With a
    prior verdict, its relevance/confidence/reason are appended to the reason and
    its confidence, class, design and flags are preserved, so the audit trail
    survives the rejection.
    """
    reason = f"excluded by study class: {matched}"
    if via:
        reason += f" ({via})"
    if prior is None or _is_blank_verdict(prior):
        return Relevance(relevant=False, reason=reason, judged_against=scope_label)
    word = {True: "relevant", False: "irrelevant", None: "unjudged"}[prior.relevant]
    reason += f" | judge: {word}"
    if prior.confidence is not None:
        reason += f" ({prior.confidence})"
    if prior.reason:
        reason += f": {prior.reason}"
    return prior.model_copy(update={
        "relevant": False,
        "reason": reason,
        "judged_against": prior.judged_against or scope_label,
    })
