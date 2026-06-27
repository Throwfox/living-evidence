"""Dual-reviewer FIND relevance judge (the /lit-search judging pattern).

Two independent reviewers (different model families) screen each study; a more-
capable tiebreaker adjudicates disagreements. Implements the tools-layer
`RelevanceJudge` Protocol, so the pipeline is unchanged. Composes three
`OpenRouterRelevanceJudge` instances. Any reviewer `JudgeUnreachable` propagates
so the pipeline fails OPEN (keeps the study).
"""
from __future__ import annotations

from collections.abc import Callable

from living_evidence.agent.openrouter_judge import OpenRouterRelevanceJudge, _default_post
from living_evidence.tools.find.relevance import coerce_protocol
from living_evidence.tools.schema.models import Relevance


def _avg_confidence(a: float | None, b: float | None) -> float | None:
    present = [c for c in (a, b) if c is not None]
    return sum(present) / len(present) if present else None


class DualReviewerRelevanceJudge:
    def __init__(self, api_key: str, reviewer_a_model: str, reviewer_b_model: str,
                 tiebreaker_model: str | None = None, tiebreaker_enabled: bool = True,
                 post: Callable[[str, dict, bytes], bytes] = _default_post):
        self._a = OpenRouterRelevanceJudge(api_key, reviewer_a_model, post=post)
        self._b = OpenRouterRelevanceJudge(api_key, reviewer_b_model, post=post)
        self._tiebreaker_enabled = bool(tiebreaker_enabled and tiebreaker_model)
        self._tb = (OpenRouterRelevanceJudge(api_key, tiebreaker_model, post=post)
                    if self._tiebreaker_enabled else None)

    def judge(self, query: str, scope: "ScreeningProtocol | str | None",
              title: str | None, abstract: str | None) -> Relevance:
        proto = coerce_protocol(scope)
        target = (proto.label if proto else "") or query
        # JudgeUnreachable from either reviewer propagates -> pipeline fails OPEN.
        va = self._a.judge(query, scope, title, abstract)
        vb = self._b.judge(query, scope, title, abstract)

        if va.relevant == vb.relevant:
            return Relevance(
                relevant=va.relevant,
                confidence=_avg_confidence(va.confidence, vb.confidence),
                reason=f"A({va.confidence}): {va.reason} | B({vb.confidence}): {vb.reason}",
                judged_against=target,
                study_class=va.study_class,
                study_design=va.study_design,
            )

        # Disagreement.
        if self._tb is not None:
            vt = self._tb.judge(query, scope, title, abstract)
            return Relevance(
                relevant=vt.relevant,
                confidence=vt.confidence,
                reason=(f"TIEBREAK({vt.confidence}): {vt.reason} "
                        f"[A={va.relevant} B={vb.relevant}]"),
                judged_against=target,
                study_class=vt.study_class,
                study_design=vt.study_design,
            )

        # No tiebreaker -> unsure -> pipeline fail-OPEN keeps the study.
        return Relevance(
            relevant=None,
            reason=f"reviewers disagree, no tiebreaker [A={va.relevant} B={vb.relevant}]",
            judged_against=target,
        )
