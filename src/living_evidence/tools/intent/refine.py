"""PICOS refine orchestration (tools layer — framework-agnostic, no LLM/HTTP).

`refine_picos` runs a deterministic vagueness pre-check and, when an intelligence
agent is supplied, augments it with the agent's clarifying questions + concrete
wording suggestions. It is READ-ONLY: it never mutates the protocol/state — the
host presents the result, the user chooses, and the existing `intent --from`
persists the accepted wording.

Fail-OPEN like the relevance judge: with no agent (no `openrouter_api_key`) or on
any agent failure, it still returns the deterministic vagueness flags plus a note,
never an error. The agent contract lives behind the `IntelligenceAgent` Protocol;
the backend raises `RefineUnreachable` on failure.
"""
from __future__ import annotations

import re
from typing import Any

# PICOS fields, in interview order.
PICOS_FIELDS = ("population", "intervention", "comparator", "outcome", "study_design")
# Fields whose *generic-but-non-empty* wording is worth flagging as vague. A
# comparator of "any/none" and an unstated study_design are legitimate answers,
# so those are only flagged when entirely empty.
_CORE_FIELDS = ("population", "intervention", "outcome")

# Bare generic tokens that carry no specific condition / agent / endpoint. A field
# made up ONLY of these (plus stopwords) reads as underspecified.
_GENERIC = {
    "patient", "patients", "adult", "adults", "people", "person", "persons",
    "population", "populations", "subject", "subjects", "participant",
    "participants", "any", "anyone", "all", "drug", "drugs", "medication",
    "medications", "therapy", "therapies", "treatment", "treatments",
    "intervention", "interventions", "outcome", "outcomes", "endpoint",
    "endpoints", "event", "events", "disease", "diseases", "condition",
    "conditions", "the", "a", "an", "of", "with", "and", "or", "for", "in",
    "to", "na", "none",
}


class RefineUnreachable(RuntimeError):
    """Raised by an intelligence backend when the refine call cannot complete."""


def _tokens(value: str) -> list[str]:
    return [t for t in re.split(r"[^0-9a-z]+", value.lower()) if t]


def _is_empty(value: Any) -> bool:
    return not (isinstance(value, str) and value.strip())


def _all_generic(value: str) -> bool:
    toks = _tokens(value)
    return bool(toks) and all(t in _GENERIC for t in toks)


def detect_vague_fields(picos: dict[str, Any]) -> dict[str, str]:
    """Return {field: reason} for PICOS fields that look underspecified.

    Empty is flagged for every field; a generic-only wording is flagged only for
    the core fields (population/intervention/outcome), where a bare noun defeats
    screening. Deterministic and offline — this is the fallback when no LLM runs.
    """
    picos = picos or {}
    out: dict[str, str] = {}
    for field in PICOS_FIELDS:
        value = picos.get(field)
        if _is_empty(value):
            out[field] = "empty"
        elif field in _CORE_FIELDS and _all_generic(value):
            out[field] = "generic — needs a specific condition, agent, or endpoint"
    return out


def refine_picos(picos: dict[str, Any], research_question: str,
                 agent: Any | None = None) -> dict[str, Any]:
    """Advisory refine of a draft PICOS. Never writes; never raises for the caller.

    Returns:
      {
        "vague_fields": {field: reason},        # deterministic pre-check
        "clarifying_questions": [str, ...],     # from the agent (else [])
        "suggestions": {field: sharper_wording},# from the agent (else {})
        "llm": bool,                            # whether the LLM call ran
        "note": str,                            # present when the LLM did not run
      }
    """
    result: dict[str, Any] = {
        "vague_fields": detect_vague_fields(picos),
        "clarifying_questions": [],
        "suggestions": {},
        "llm": False,
    }
    if agent is None:
        result["note"] = ("LLM refiner off (no openrouter_api_key); "
                          "showing deterministic vagueness flags only")
        return result
    try:
        out = agent.refine_picos(picos or {}, research_question or "")
    except RefineUnreachable as exc:
        result["note"] = f"LLM refiner unreachable ({exc}); deterministic flags only"
        return result
    cq = out.get("clarifying_questions") if isinstance(out, dict) else None
    sg = out.get("suggestions") if isinstance(out, dict) else None
    result["clarifying_questions"] = [str(q) for q in cq] if isinstance(cq, list) else []
    result["suggestions"] = ({k: str(v) for k, v in sg.items() if k in PICOS_FIELDS}
                             if isinstance(sg, dict) else {})
    result["llm"] = True
    return result
