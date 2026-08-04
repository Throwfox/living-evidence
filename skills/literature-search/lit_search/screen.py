"""LLM pre-screen call + inclusion/exclusion-criteria-driven routing (standalone mode).

Screening decisions are driven by the Protocol phase's explicit inclusion/
exclusion criteria (see lit_search.protocol.Protocol), not by a raw PICO
field-match heuristic - the old "does extracted_I/extracted_O look similar
enough" ranking is gone; extracted_P/I/C/O/DS are still requested and
returned for the human-review comparison table, but no longer drive
auto-routing.

Fail-open: preprint sources and any record still missing an abstract route
to exclude/pending without an LLM call; a clear per-criterion signal
auto-routes; everything else, including an LLM/network outage, surfaces to
human review - see SKILL.md's Phase - Screen section.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable, Optional

CompleteJSON = Callable[[str], dict]

PREPRINT_SOURCES = ("medrxiv", "biorxiv", "ssrn")

SCREEN_PROMPT_TEMPLATE = """\
You are screening a paper for a literature review against explicit inclusion and
exclusion criteria.

Research objective: {research_objective}
Population (P): {P}
Intervention (I): {I}
Comparator (C): {C}
Outcome (O): {O}
Study design / data source: {study_design}
Study year period: {study_year_period}
Study type of interest: {study_type}

Inclusion criteria (paper must satisfy ALL to be included):
{inclusion_block}

Exclusion criteria (paper is excluded if it triggers ANY):
{exclusion_block}

Exclude keywords: {exclude_keywords}

Abstract:
{abstract}

Return ONLY JSON with keys: decision (include|exclude|unsure), confidence (high|low),
reasoning, inclusion_met (one boolean per inclusion criterion, in order),
exclusion_triggered (one boolean per exclusion criterion, in order),
extracted_objective, extracted_P, extracted_I, extracted_C, extracted_O, extracted_DS,
possible_keywords (list of strings)."""


def _numbered_block(criteria: list[str]) -> str:
    if not criteria:
        return "(none specified)"
    return "\n".join(f"{i + 1}. {c}" for i, c in enumerate(criteria))


def build_prompt(protocol: dict, abstract: str, exclude_keywords: list[str]) -> str:
    return SCREEN_PROMPT_TEMPLATE.format(
        research_objective=protocol.get("research_objective", ""),
        P=protocol.get("P", protocol.get("population", "")),
        I=protocol.get("I", protocol.get("intervention", "")),
        C=protocol.get("C", protocol.get("comparator", "")),
        O=protocol.get("O", protocol.get("outcome", "")),
        study_design=protocol.get("study_design", ""),
        study_year_period=protocol.get("study_year_period", ""),
        study_type=protocol.get("study_type", ""),
        inclusion_block=_numbered_block(protocol.get("inclusion", [])),
        exclusion_block=_numbered_block(protocol.get("exclusion", [])),
        exclude_keywords=", ".join(exclude_keywords),
        abstract=abstract,
    )


def is_preprint(record: dict) -> bool:
    journal = (record.get("journal") or "").lower()
    source = (record.get("source") or "").lower()
    return any(p in journal or p in source for p in PREPRINT_SOURCES)


def route(record: dict, llm: Optional[dict], protocol: dict) -> str:
    if is_preprint(record):
        return "exclude"
    if record.get("abstract") is None or llm is None:
        return "pending"

    confidence = llm.get("confidence")
    inclusion = protocol.get("inclusion", [])
    exclusion = protocol.get("exclusion", [])

    if inclusion or exclusion:
        exclusion_triggered = llm.get("exclusion_triggered") or []
        inclusion_met = llm.get("inclusion_met") or []
        if confidence == "high" and any(exclusion_triggered):
            return "exclude"
        if confidence == "high" and inclusion_met and all(inclusion_met) and not any(exclusion_triggered):
            return "include"
        return "pending"

    # No criteria defined yet (Protocol phase not run/incomplete) - fall back to a
    # plain decision/confidence signal rather than refusing to route at all.
    decision = llm.get("decision")
    if decision == "exclude" and confidence == "high":
        return "exclude"
    if decision == "include" and confidence == "high":
        return "include"
    return "pending"


def screen_record(
    record: dict,
    protocol: dict,
    exclude_keywords: list[str],
    complete_json: CompleteJSON,
) -> dict:
    """Screen one record; returns the screening_results.jsonl entry shape."""
    llm: Optional[dict] = None
    if not is_preprint(record) and record.get("abstract") is not None:
        prompt = build_prompt(protocol, record["abstract"], exclude_keywords)
        try:
            llm = complete_json(prompt)
        except Exception:
            llm = None  # fail-open: network/LLM outage surfaces to human review

    decision = route(record, llm, protocol)
    llm = llm or {}
    return {
        "paper_id": record.get("paper_id"),
        "title": record.get("title"),
        "abstract": record.get("abstract"),
        "source": record.get("source"),
        "round": record.get("round"),
        "llm_decision": llm.get("decision"),
        "llm_confidence": llm.get("confidence"),
        "llm_reasoning": llm.get("reasoning"),
        "inclusion_met": llm.get("inclusion_met", []),
        "exclusion_triggered": llm.get("exclusion_triggered", []),
        "extracted_objective": llm.get("extracted_objective"),
        "extracted_P": llm.get("extracted_P"),
        "extracted_I": llm.get("extracted_I"),
        "extracted_C": llm.get("extracted_C"),
        "extracted_O": llm.get("extracted_O"),
        "extracted_DS": llm.get("extracted_DS"),
        "possible_keywords": llm.get("possible_keywords", []),
        "human_decision": None,
        "human_override": False,
        "final_decision": decision,
        "comment": None,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
