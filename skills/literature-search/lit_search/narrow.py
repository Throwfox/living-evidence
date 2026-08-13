"""AI-assist for the Protocol form: narrowing vague PICOS fields into
concrete wording options (with rationale + clarifying questions), drafting a
full PICOS from a research objective, drafting inclusion/exclusion/
scope_string from a confirmed PICOS, and expanding PICOS fields into query
term lists. All four take an injected `complete_json: Callable[[str], dict]`
-- screen.py's own convention -- so the network call lives only behind the
protocol-narrow/protocol-draft-picos/protocol-draft/protocol-draft-queries
CLI subcommands; this module is fully offline-testable. Fail-open throughout:
an LLM outage or malformed response degrades to an empty result plus a
`note`, never an exception.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Callable

CompleteJSON = Callable[[str], dict]

_CRITERIA_RULES_PATH = Path(__file__).resolve().parent.parent / "criteria-writing-rules.md"
_PICO_RULES_PATH = Path(__file__).resolve().parent.parent / "PICO-writing-rules.md"


def _criteria_writing_rules() -> str:
    """The shared style guide both this AI-assist path and the conversational
    skill (an agent following SKILL.md directly) draft criteria against --
    see criteria-writing-rules.md. Fails open to an empty string if the file
    is ever missing, same fail-open spirit as an LLM outage."""
    try:
        return _CRITERIA_RULES_PATH.read_text(encoding="utf-8")
    except OSError:
        return ""


def _pico_writing_rules() -> str:
    """The shared style guide both this AI-assist path and the conversational
    skill draft PICO against -- see PICO-writing-rules.md. Fails open to an
    empty string if the file is ever missing."""
    try:
        return _PICO_RULES_PATH.read_text(encoding="utf-8")
    except OSError:
        return ""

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
        "objective alone. This PICO seeds a literature SEARCH for target-trial-emulation "
        "studies on this topic -- it is NOT describing one already-completed study's exact "
        "protocol. Keep population/intervention/comparator/outcome to ONE OR TWO SENTENCES "
        "each, describing the general class/category a search should match, not a specific "
        "instance of it. Never invent a specific number, institution name, registry/database "
        "name, or exact date window that the research objective doesn't provide -- if a "
        "detail isn't given, leave it general rather than fabricating a plausible-sounding "
        "specific; those protocol-level specifics get confirmed later, once actual studies "
        "are found and extracted, not invented here.\n\n"
        "Propose one concrete best-guess value for each field below, following these "
        "conventions:\n"
        "- population: who/what.\n"
        "- intervention: the exposure/treatment/intervention of interest.\n"
        "- comparator: any/none, or a specific comparator.\n"
        "- outcome: the outcome(s) of interest.\n"
        "- study_design: human studies only? preclinical excluded? claims/EHR/registry preference? "
        "(the DATA-SOURCE type.)\n"
        "- study_type: what study designs should this search target (e.g. observational/cohort, "
        "target-trial-emulation, RCT, or excluding case reports/reviews/editorials) -- this is about "
        "the paper's design, distinct from the data-source question above.\n"
        "- study_year_period: if unsure, default to the most recent 5 calendar years.\n\n"
        "Follow this style guide when wording population/intervention/comparator/outcome:\n\n"
        + _pico_writing_rules() + "\n\n"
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
    """Draft SCREENING inclusion/exclusion criteria (does a found paper
    belong in the review corpus?) + a scope_string paragraph, from a
    confirmed PICOS -- NOT the patient-eligibility criteria of any one
    underlying TTE study, see criteria-writing-rules.md. Fails open to blank
    lists/string plus a note."""
    prompt = (
        "You draft SCREENING criteria for a literature review -- rules for deciding whether a "
        "paper FOUND BY THE SEARCH belongs in the review corpus. These are NOT the patient-"
        "eligibility criteria of any one underlying study (age thresholds, enrollment windows, "
        "care-setting exclusions) -- those are properties of whatever paper the search finds, "
        "extracted later, never a gate on corpus membership here.\n\n"
        "Given the confirmed PICOS below, write a few numbered, checkable inclusion and "
        "exclusion rules. Every boundary just confirmed -- including the study year period and "
        "study type, not just population/intervention/outcome -- must show up here as its own "
        "explicit criterion (e.g. \"Include: published {study_year_period}\", \"Include: "
        "{study_type} design\", \"Exclude: case reports, editorials, conference abstracts\"), "
        "not just live implicitly inside the PICOS fields. Also include a functional "
        "target-trial-emulation check: accept a paper that implements TTE's core components (a "
        "defined time zero, eligibility criteria, treatment strategies, outcome definitions, and "
        "a stated confounding-control method) even when the paper never uses the phrase \"target "
        "trial emulation\" -- and exclude a paper that name-drops the term without actually "
        "specifying a target trial or protocol. Do NOT restate the population/intervention/"
        "comparator/outcome fields verbatim as their own inclusion criteria -- a criterion only "
        "earns its place here if it encodes a boundary not already captured by the PICO fields "
        "above (e.g. a publication-type filter, the functional TTE check above, a domain-scope "
        "narrowing), not a repeat of what P/I/C/O already say. Then author a scope_string: a "
        "rich, multi-criterion paragraph making every boundary explicit -- spell out unions/"
        "exclusions when that's the intent, don't silently pick just one boundary.\n\n"
        "Follow this style guide when wording each criterion:\n\n"
        + _criteria_writing_rules() + "\n\n"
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
    per-source query builder to OR together - based on the PICOS defined
    earlier (population/intervention/comparator/outcome/study_design/
    study_year_period/study_type), since this now runs BEFORE inclusion/
    exclusion criteria are drafted. Deliberately NOT asking the LLM to write
    source-specific Boolean syntax directly - that stays with the existing
    deterministic builder, which already gets each source's date-range/
    pub-type-exclusion syntax right; this only extracts keywords."""
    prompt = (
        "You expand a literature-search PICOS into keyword/synonym lists for building "
        "per-source Boolean search queries. For each of population/intervention/outcome/"
        "study_type, return the COMPLETE list of terms to OR together: start from whatever "
        "is already in that field's text (comma-separated), then ADD any additional terms, "
        "synonyms, or drug/condition names implied by the research objective and the rest of "
        "the PICOS below that aren't already covered. Keep each list SHORT and high-signal "
        "(roughly 3 to 6 terms) - do not explode into many near-duplicate synonyms; when "
        "several wordings mean the same thing (e.g. a drug class plus specific brand names, "
        "or an abbreviation plus its expansion), merge them into a single combined term "
        "(e.g. \"GLP-1 receptor agonist OR GLP-1 RA\") rather than listing each variant as "
        "its own separate entry.\n\n"
        + _picos_brief(protocol) + "\n\n"
        'Return ONLY JSON: {"population_terms": ["..."], "intervention_terms": ["..."], '
        '"outcome_terms": ["..."], "study_type_terms": ["..."]}.'
    )
    try:
        out = complete_json(prompt)
    except Exception as exc:
        return {**{f: [] for f in _QUERY_TERM_FIELDS}, "note": f"LLM unreachable: {exc}"}

    out = out if isinstance(out, dict) else {}
    return {**{f: _str_list(out.get(f)) for f in _QUERY_TERM_FIELDS}, "note": None}
