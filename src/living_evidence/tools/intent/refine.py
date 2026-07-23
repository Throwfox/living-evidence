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
                 agent: Any | None = None, field: str | None = None) -> dict[str, Any]:
    """Advisory refine of a draft PICOS. Never writes; never raises for the caller.

    When `field` is given, scopes the call to that one PICOS component -- the
    agent is asked to focus on it, and the result's `options` is additionally
    filtered to that field alone (defensive: don't trust the agent to comply).

    Returns:
      {
        "vague_fields": {field: reason},         # deterministic pre-check
        "clarifying_questions": [str, ...],      # open (non-wording) questions from the agent (else [])
        "options": {field: [{"wording": str, "reasoning": str}, ...]},  # up to 3/field (else {})
        "llm": bool,                             # whether the LLM call ran
        "note": str,                             # present when the LLM did not run
      }
    """
    result: dict[str, Any] = {
        "vague_fields": detect_vague_fields(picos),
        "clarifying_questions": [],
        "options": {},
        "llm": False,
    }
    if agent is None:
        result["note"] = ("LLM refiner off (no openrouter_api_key); "
                          "showing deterministic vagueness flags only")
        return result
    try:
        out = agent.refine_picos(picos or {}, research_question or "", field=field)
    except RefineUnreachable as exc:
        result["note"] = f"LLM refiner unreachable ({exc}); deterministic flags only"
        return result
    cq = out.get("clarifying_questions") if isinstance(out, dict) else None
    opts = out.get("options") if isinstance(out, dict) else None
    result["clarifying_questions"] = [str(q) for q in cq] if isinstance(cq, list) else []
    options = _sanitize_options(opts)
    if field is not None:
        options = {field: options[field]} if field in options else {}
    result["options"] = options
    result["llm"] = True
    return result


def _sanitize_options(opts: Any) -> dict[str, list[dict[str, str]]]:
    """Keep only well-shaped {field: [{"wording": str, "reasoning": str}, ...]}
    entries from untrusted agent JSON, capped at 3 per field. Malformed items
    (not a dict, or missing/empty `wording`) are dropped rather than raising --
    this function fails open like the rest of refine_picos."""
    if not isinstance(opts, dict):
        return {}
    out: dict[str, list[dict[str, str]]] = {}
    for field, items in opts.items():
        if field not in PICOS_FIELDS or not isinstance(items, list):
            continue
        cleaned: list[dict[str, str]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            wording = item.get("wording")
            if not (isinstance(wording, str) and wording.strip()):
                continue
            cleaned.append({"wording": wording, "reasoning": str(item.get("reasoning") or "")})
            if len(cleaned) == 3:
                break
        if cleaned:
            out[field] = cleaned
    return out
