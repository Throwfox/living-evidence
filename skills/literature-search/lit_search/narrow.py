"""AI-assist for the Protocol form: narrowing vague PICOS fields into
concrete wording options (with rationale + clarifying questions), and
drafting inclusion/exclusion/scope_string from a confirmed PICOS. Both take
an injected `complete_json: Callable[[str], dict]` -- screen.py's own
convention -- so the network call lives only behind the protocol-narrow/
protocol-draft CLI subcommands; this module is fully offline-testable.
Fail-open throughout: an LLM outage or malformed response degrades to an
empty result plus a `note`, never an exception.
"""
from __future__ import annotations

import re
from typing import Any, Callable

CompleteJSON = Callable[[str], dict]

PICOS_FIELDS = ("population", "intervention", "comparator", "outcome", "study_design")
_CORE_FIELDS = ("population", "intervention", "outcome")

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


def _tokens(value: str) -> list[str]:
    return [t for t in re.split(r"[^0-9a-z]+", value.lower()) if t]


def _is_empty(value: Any) -> bool:
    return not (isinstance(value, str) and value.strip())


def _all_generic(value: str) -> bool:
    toks = _tokens(value)
    return bool(toks) and all(t in _GENERIC for t in toks)


def detect_vague_fields(protocol: dict[str, Any]) -> dict[str, str]:
    """Return {field: reason} for PICOS fields that look underspecified.
    Empty is flagged for every field; generic-only wording is flagged only
    for the core fields (population/intervention/outcome), where a bare noun
    defeats screening."""
    protocol = protocol or {}
    out: dict[str, str] = {}
    for field in PICOS_FIELDS:
        value = protocol.get(field)
        if _is_empty(value):
            out[field] = "empty"
        elif field in _CORE_FIELDS and _all_generic(value):
            out[field] = "generic — needs a specific condition, agent, or endpoint"
    return out


def _picos_brief(protocol: dict) -> str:
    lines = [f"- research objective: {protocol.get('research_objective', '')}"]
    lines += [f"- {f}: {protocol.get(f) or '(blank)'}"
             for f in (*PICOS_FIELDS, "study_year_period", "study_type")]
    return "\n".join(lines)


def _numbered(items: list[str]) -> str:
    return "\n".join(f"{i + 1}. {c}" for i, c in enumerate(items)) if items else "(none specified)"


def _str_list(value: Any) -> list[str]:
    return [str(x) for x in value] if isinstance(value, list) else []


def _sanitize_options(value: Any, allowed_fields: set[str]) -> dict[str, list[dict[str, str]]]:
    if not isinstance(value, dict):
        return {}
    out: dict[str, list[dict[str, str]]] = {}
    for field, items in value.items():
        if field not in allowed_fields or not isinstance(items, list):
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


def narrow_picos(protocol: dict[str, Any], complete_json: CompleteJSON, *,
                 field: str | None = None) -> dict[str, Any]:
    """Up to 3 alternative wordings (+ rationale) per targeted PICOS field,
    plus open clarifying questions. `field` scopes the call to one component
    and bypasses the vagueness gate (an explicit "narrow this field" click
    should work even on an already-decent answer); with no `field`, only
    fields `detect_vague_fields` flags are sent to the LLM at all."""
    if field is not None:
        target_fields = [field]
    else:
        target_fields = list(detect_vague_fields(protocol))
        if not target_fields:
            return {"clarifying_questions": [], "options": {}, "note": "no vague fields detected"}

    prompt = (
        "You are helping narrow a literature-review PICOS protocol. Given the current "
        "draft below, propose up to 3 concrete, specific wording alternatives (with a "
        "short rationale each) for ONLY these field(s): " + ", ".join(target_fields) + ".\n\n"
        + _picos_brief(protocol) + "\n\n"
        'Return ONLY JSON: {"clarifying_questions": ["..."], '
        '"options": {"<field>": [{"wording": "...", "reasoning": "..."}]}}.'
    )
    try:
        out = complete_json(prompt)
    except Exception as exc:  # fail-open: network/LLM outage surfaces as a note, not a crash
        return {"clarifying_questions": [], "options": {}, "note": f"LLM unreachable: {exc}"}

    return {
        "clarifying_questions": _str_list(out.get("clarifying_questions") if isinstance(out, dict) else None),
        "options": _sanitize_options(out.get("options") if isinstance(out, dict) else None, set(target_fields)),
        "note": None,
    }


_DRAFT_PICOS_FIELDS = (*PICOS_FIELDS, "study_year_period", "study_type")


def draft_picos(research_objective: str, complete_json: CompleteJSON) -> dict[str, Any]:
    """A single best-guess fill for all 7 PICO/design/period/type fields from
    just the research objective -- unlike narrow_picos (which proposes
    options), this returns concrete values directly. Fails open to blank
    strings + a note."""
    prompt = (
        "You draft a starting PICOS protocol for a literature review from a research "
        "objective alone. Propose one concrete best-guess value for each field below - "
        "if unsure about the study year period, default to the most recent 5 calendar years.\n\n"
        f"Research objective: {research_objective}\n\n"
        'Return ONLY JSON: {"population": "...", "intervention": "...", "comparator": "...", '
        '"outcome": "...", "study_design": "...", "study_year_period": "...", "study_type": "..."}.'
    )
    try:
        out = complete_json(prompt)
    except Exception as exc:
        return {**{f: "" for f in _DRAFT_PICOS_FIELDS}, "note": f"LLM unreachable: {exc}"}

    out = out if isinstance(out, dict) else {}
    return {**{f: (str(out[f]) if isinstance(out.get(f), str) else "") for f in _DRAFT_PICOS_FIELDS},
           "note": None}


def draft_criteria(protocol: dict[str, Any], complete_json: CompleteJSON) -> dict[str, Any]:
    """Draft inclusion/exclusion criteria + a scope_string paragraph from a
    confirmed PICOS. Fails open to blank lists/string plus a note."""
    prompt = (
        "You help set up a literature-screening protocol. Given the confirmed PICOS "
        "below, write a few numbered, checkable inclusion and exclusion rules, then a "
        "rich scope_string paragraph making population/outcome boundaries explicit.\n\n"
        + _picos_brief(protocol) + "\n\n"
        'Return ONLY JSON: {"inclusion": ["..."], "exclusion": ["..."], "scope_string": "..."}.'
    )
    try:
        out = complete_json(prompt)
    except Exception as exc:
        return {"inclusion": [], "exclusion": [], "scope_string": "", "note": f"LLM unreachable: {exc}"}

    out = out if isinstance(out, dict) else {}
    scope_string = out.get("scope_string")
    return {
        "inclusion": _str_list(out.get("inclusion")),
        "exclusion": _str_list(out.get("exclusion")),
        "scope_string": str(scope_string) if isinstance(scope_string, str) else "",
        "note": None,
    }


_QUERY_TERM_FIELDS = ("population_terms", "intervention_terms", "outcome_terms", "study_type_terms")


def draft_queries(protocol: dict[str, Any], complete_json: CompleteJSON) -> dict[str, Any]:
    """Expand P/I/O/study_type into complete term lists for the deterministic
    per-source query builder to OR together - starting from whatever's
    already in each field's text, plus terms/synonyms the LLM finds implied
    by the inclusion/exclusion criteria. Deliberately NOT asking the LLM to
    write source-specific Boolean syntax directly - that stays with the
    existing deterministic builder, which already gets each source's date-
    range/pub-type-exclusion syntax right; this only extracts keywords."""
    prompt = (
        "You expand a literature-search PICOS into keyword/synonym lists for building "
        "per-source Boolean search queries. For each of population/intervention/outcome/"
        "study_type, return the COMPLETE list of terms to OR together: start from whatever "
        "is already in that field's text (comma-separated), then ADD any additional terms, "
        "synonyms, drug/condition names, or study-type words implied by the inclusion/"
        "exclusion criteria below that aren't already covered.\n\n"
        + _picos_brief(protocol) + "\n\n"
        f"Inclusion criteria:\n{_numbered(protocol.get('inclusion') or [])}\n\n"
        f"Exclusion criteria:\n{_numbered(protocol.get('exclusion') or [])}\n\n"
        'Return ONLY JSON: {"population_terms": ["..."], "intervention_terms": ["..."], '
        '"outcome_terms": ["..."], "study_type_terms": ["..."]}.'
    )
    try:
        out = complete_json(prompt)
    except Exception as exc:
        return {**{f: [] for f in _QUERY_TERM_FIELDS}, "note": f"LLM unreachable: {exc}"}

    out = out if isinstance(out, dict) else {}
    return {**{f: _str_list(out.get(f)) for f in _QUERY_TERM_FIELDS}, "note": None}
