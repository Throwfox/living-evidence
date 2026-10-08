"""Dual-reviewer FIND relevance judge (the /lit-search judging pattern).

Two independent reviewers (different model families) screen each study; a more-
capable tiebreaker adjudicates disagreements. Implements the tools-layer
`RelevanceJudge` Protocol, so the pipeline is unchanged. Composes three
`OpenRouterRelevanceJudge` instances. Any reviewer `JudgeUnreachable` propagates
so the pipeline fails OPEN (keeps the study). When the reviewers agree on
relevance, study class/design is forwarded only if they agree on it too; a
disagreement leaves it unresolved and raises a review flag.
"""
from __future__ import annotations

from collections.abc import Callable

from living_evidence.agent.openrouter_judge import OpenRouterRelevanceJudge, _default_post
from living_evidence.tools.find.relevance import coerce_protocol
from living_evidence.tools.schema.models import Relevance


def _avg_confidence(a: float | None, b: float | None) -> float | None:
    present = [c for c in (a, b) if c is not None]
    return sum(present) / len(present) if present else None


def _consensus_class(va: Relevance, vb: Relevance) -> tuple[str | None, str | None, list[str]]:
    """Class/design both reviewers agree on. A reviewer that returned none
    abstains (the other's value stands). A real disagreement leaves the field
    unresolved and raises a review flag instead of letting one model decide."""
    flags: list[str] = []
    ca, cb = va.study_class, vb.study_class
    if ca and cb and ca != cb:
        flags.append(f"reviewers disagree on study class ({ca} vs {cb})")
        return None, None, flags
    cls = ca or cb
    da, db = va.study_design, vb.study_design
    if da and db and da != db:
        flags.append(f"reviewers disagree on study design ({da} vs {db})")
        return cls, None, flags
    return cls, da or db, flags


class DualReviewerRelevanceJudge:
    def __init__(self, api_key: str, reviewer_a_model: str, reviewer_b_model: str,
                 tiebreaker_model: str | None = None, tiebreaker_enabled: bool = True,
                 post: Callable[[str, dict, bytes], bytes] = _default_post):
        self._a = OpenRouterRelevanceJudge(api_key, reviewer_a_model, post=post)
        self._b = OpenRouterRelevanceJudge(api_key, reviewer_b_model, post=post)
        self._tiebreaker_enabled = bool(tiebreaker_enabled and tiebreaker_model)
        self._tb = (OpenRouterRelevanceJudge(api_key, tiebreaker_model, post=post)
                    if self._tiebreaker_enabled else None)
        self.last_trace: list[dict] = []

    def judge(self, query: str, scope: "ScreeningProtocol | str | None",
              title: str | None, abstract: str | None) -> Relevance:
        proto = coerce_protocol(scope)
        target = (proto.label if proto else "") or query
        # JudgeUnreachable from either reviewer propagates -> pipeline fails OPEN.
        try:
            va = self._a.judge(query, scope, title, abstract)
        finally:
            self.last_trace = [{**x, "role": "reviewer_a"} for x in self._a.last_trace]
        try:
            vb = self._b.judge(query, scope, title, abstract)
        finally:
            self.last_trace = [
                *[{**x, "role": "reviewer_a"} for x in self._a.last_trace],
                *[{**x, "role": "reviewer_b"} for x in self._b.last_trace],
            ]
        trace = [
            *[{**item, "role": "reviewer_a"} for item in va.decision_trace],
            *[{**item, "role": "reviewer_b"} for item in vb.decision_trace],
        ]
        self.last_trace = trace

        if va.relevant == vb.relevant:
            cls, design, flags = _consensus_class(va, vb)
            return Relevance(
                relevant=va.relevant,
                confidence=_avg_confidence(va.confidence, vb.confidence),
                reason=f"A({va.confidence}): {va.reason} | B({vb.confidence}): {vb.reason}",
                judged_against=target,
                study_class=cls,
                study_design=design,
                flags=flags,
                backend="openrouter", model=f"{va.model}+{vb.model}",
                prompt_version=va.prompt_version, decision_trace=trace,
            )

        # Disagreement.
        if self._tb is not None:
            tiebreak_input = {
                "reviewer_a": va.model_dump(mode="json"),
                "reviewer_b": vb.model_dump(mode="json"),
            }
            try:
                vt = self._tb.judge(
                    query, scope, title, abstract,
                    prior_decisions=tiebreak_input,
                )
            finally:
                tb_trace = getattr(self._tb, "last_trace", [])
                self.last_trace = [
                    *trace,
                    *[{**item, "role": "tiebreaker",
                       "tiebreak_input": tiebreak_input} for item in tb_trace],
                ]
            trace = self.last_trace
            self.last_trace = trace
            return Relevance(
                relevant=vt.relevant,
                confidence=vt.confidence,
                reason=(f"TIEBREAK({vt.confidence}): {vt.reason} "
                        f"[A={va.relevant} B={vb.relevant}]"),
                judged_against=target,
                study_class=vt.study_class,
                study_design=vt.study_design,
                backend="openrouter", model=f"{va.model}+{vb.model}+{vt.model}",
                prompt_version=vt.prompt_version, decision_trace=trace,
            )

        # No tiebreaker -> unsure -> pipeline fail-OPEN keeps the study.
        return Relevance(
            relevant=None,
            reason=f"reviewers disagree, no tiebreaker [A={va.relevant} B={vb.relevant}]",
            judged_against=target,
            backend="openrouter", model=f"{va.model}+{vb.model}",
            prompt_version=va.prompt_version, decision_trace=trace,
        )
