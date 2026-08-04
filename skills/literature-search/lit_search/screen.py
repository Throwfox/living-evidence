"""LLM pre-screen call + broad/narrow routing rules (standalone mode).

Fail-open: preprint sources auto-exclude, clear on-topic/off-topic signal
auto-routes, everything else (including a missing abstract or an LLM/network
outage) surfaces to human review rather than being silently dropped - see
SKILL.md's Phase - Screen section.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable, Optional

CompleteJSON = Callable[[str], dict]

PREPRINT_SOURCES = ("medrxiv", "biorxiv", "ssrn")

SCREEN_PROMPT_TEMPLATE = """\
You are screening a paper for a literature review.

Research objective: {research_objective}
Population (P): {P}
Intervention (I): {I}
Comparator (C): {C}
Outcome (O): {O}
Data source type: {data_source_type}
Exclude keywords: {exclude_keywords}

Abstract:
{abstract}

Return ONLY JSON with keys: decision (include|exclude|unsure), confidence (high|low),
reasoning, extracted_objective, extracted_P, extracted_I, extracted_C, extracted_O,
extracted_DS, possible_keywords (list of strings)."""


def build_prompt(pico: dict, abstract: str, exclude_keywords: list[str]) -> str:
    return SCREEN_PROMPT_TEMPLATE.format(
        research_objective=pico.get("research_objective", ""),
        P=pico.get("P", ""), I=pico.get("I", ""), C=pico.get("C", ""), O=pico.get("O", ""),
        data_source_type=pico.get("data_source_type", ""),
        exclude_keywords=", ".join(exclude_keywords),
        abstract=abstract,
    )


def is_preprint(record: dict) -> bool:
    journal = (record.get("journal") or "").lower()
    source = (record.get("source") or "").lower()
    return any(p in journal or p in source for p in PREPRINT_SOURCES)


def route(record: dict, llm: Optional[dict]) -> str:
    if is_preprint(record):
        return "exclude"
    if record.get("abstract") is None or llm is None:
        return "pending"

    decision = llm.get("decision")
    confidence = llm.get("confidence")
    extracted_i = llm.get("extracted_I")
    extracted_o = llm.get("extracted_O")

    if decision == "exclude" and confidence == "high" and not (extracted_i or extracted_o):
        return "exclude"
    if decision == "include" and confidence == "high" and extracted_i and extracted_o:
        return "include"
    return "pending"


def screen_record(
    record: dict,
    pico: dict,
    exclude_keywords: list[str],
    complete_json: CompleteJSON,
) -> dict:
    """Screen one record; returns the screening_results.jsonl entry shape."""
    llm: Optional[dict] = None
    if not is_preprint(record) and record.get("abstract") is not None:
        prompt = build_prompt(pico, record["abstract"], exclude_keywords)
        try:
            llm = complete_json(prompt)
        except Exception:
            llm = None  # fail-open: network/LLM outage surfaces to human review

    decision = route(record, llm)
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
