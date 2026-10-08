"""Dual-reviewer FIND relevance judge (the /lit-search judging pattern).

Two independent reviewers (different model families) screen each study; a more-
capable tiebreaker adjudicates disagreements. Implements the tools-layer
`RelevanceJudge` Protocol, so the pipeline is unchanged. Composes three
`OpenRouterRelevanceJudge` instances. If ONE reviewer is unreachable, the other's
answer is not discarded: it becomes a flagged single-reviewer verdict that never
rejects on its own (relevant stays True; a False becomes unsure, so the pipeline
keeps the study) and withholds class/design, which need reviewer consensus. If
BOTH are unreachable, `JudgeUnreachable` propagates so the pipeline fails OPEN
(keeps the study). When the reviewers agree on relevance, study class/design is
forwarded only if they agree on it too; a disagreement leaves it unresolved and
raises a review flag, and a value only one reviewer supplied is forwarded but
named in `unconfirmed_fields` (the pipeline never excludes on it).
"""
from __future__ import annotations

from collections.abc import Callable

from living_evidence.agent.openrouter_judge import OpenRouterRelevanceJudge, _default_post
from living_evidence.tools.find.relevance import JudgeUnreachable, coerce_protocol
from living_evidence.tools.schema.models import Relevance


def _avg_confidence(a: float | None, b: float | None) -> float | None:
    present = [c for c in (a, b) if c is not None]
    return sum(present) / len(present) if present else None


def _consensus_class(va: Relevance, vb: Relevance
                     ) -> tuple[str | None, str | None, list[str], list[str]]:
    """Class/design for two agreeing reviewers: ``(cls, design, flags, unconfirmed)``.

    A value both reviewers gave is confirmed. A value only ONE reviewer gave is
    still returned but named in ``unconfirmed`` - the pipeline never excludes on
    (or adopts) it, so one model cannot decide a rejection (a malformed class
    from one reviewer arrives here as None). A real disagreement leaves the field
    unresolved and raises a review flag."""
    flags: list[str] = []
    unconfirmed: list[str] = []
    ca, cb = va.study_class, vb.study_class
    if ca and cb and ca != cb:
        flags.append(f"reviewers disagree on study class ({ca} vs {cb})")
        return None, None, flags, unconfirmed
    cls = ca or cb
    if cls and not (ca and cb):
        unconfirmed.append("study_class")
    da, db = va.study_design, vb.study_design
    if da and db and da != db:
        flags.append(f"reviewers disagree on study design ({da} vs {db})")
        return cls, None, flags, unconfirmed
    design = da or db
    if design and not (da and db):
        unconfirmed.append("study_design")
    return cls, design, flags, unconfirmed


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

    @staticmethod
    def _try(judge, query, scope, title, abstract):
        try:
            return judge.judge(query, scope, title, abstract), None
        except JudgeUnreachable as exc:
            return None, str(exc)

    def _single(self, v: Relevance, missing: str, err: str | None, target: str) -> Relevance:
        """Only one reviewer answered. Keep their verdict readable but never let
        it reject on its own: relevant stays True, a False becomes None (unsure).
        Class/design are withheld — exclusion requires reviewer consensus."""
        return Relevance(
            relevant=True if v.relevant else None,
            confidence=v.confidence,
            reason=(f"SINGLE-REVIEWER({v.confidence}): {v.reason} "
                    f"[reviewer {missing} unreachable: {err}; verdict={v.relevant}; "
                    f"class={v.study_class}/{v.study_design}]"),
            judged_against=target,
            backend=v.backend, model=v.model, prompt_version=v.prompt_version,
            decision_trace=list(self.last_trace),
            flags=[f"single reviewer (reviewer {missing} unreachable)"],
        )

    def judge(self, query: str, scope: "ScreeningProtocol | str | None",
              title: str | None, abstract: str | None) -> Relevance:
        proto = coerce_protocol(scope)
        target = (proto.label if proto else "") or query
        va, ea = self._try(self._a, query, scope, title, abstract)
        vb, eb = self._try(self._b, query, scope, title, abstract)
        # Audit trail covers BOTH reviewers, including a failed one's failure trace.
        self.last_trace = [
            *[{**x, "role": "reviewer_a"} for x in self._a.last_trace],
            *[{**x, "role": "reviewer_b"} for x in self._b.last_trace],
        ]
        if va is None and vb is None:
            raise JudgeUnreachable(f"both reviewers unreachable: A: {ea}; B: {eb}")
        if va is None or vb is None:
            survivor, missing, err = (vb, "A", ea) if va is None else (va, "B", eb)
            return self._single(survivor, missing, err, target)
        trace = [
            *[{**item, "role": "reviewer_a"} for item in va.decision_trace],
            *[{**item, "role": "reviewer_b"} for item in vb.decision_trace],
        ]
        self.last_trace = trace

        if va.relevant == vb.relevant:
            cls, design, flags, unconfirmed = _consensus_class(va, vb)
            return Relevance(
                relevant=va.relevant,
                confidence=_avg_confidence(va.confidence, vb.confidence),
                reason=f"A({va.confidence}): {va.reason} | B({vb.confidence}): {vb.reason}",
                judged_against=target,
                study_class=cls,
                study_design=design,
                flags=flags,
                unconfirmed_fields=unconfirmed,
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
            # The tiebreaker's class/design is confirmed only if it matches a
            # reviewer's; otherwise one model alone supplied it.
            unconfirmed = []
            if vt.study_class is not None and vt.study_class not in (
                    va.study_class, vb.study_class):
                unconfirmed.append("study_class")
            if vt.study_design is not None and vt.study_design not in (
                    va.study_design, vb.study_design):
                unconfirmed.append("study_design")
            return Relevance(
                relevant=vt.relevant,
                confidence=vt.confidence,
                reason=(f"TIEBREAK({vt.confidence}): {vt.reason} "
                        f"[A={va.relevant} B={vb.relevant}]"),
                judged_against=target,
                study_class=vt.study_class,
                study_design=vt.study_design,
                unconfirmed_fields=unconfirmed,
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
