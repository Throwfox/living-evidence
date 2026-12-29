"""Comparing the numbers an abstract prints with a study's findings.

A number is `matched` when a finding says it, `different` when the finding for that
result has another value or interval, and `missing` when no finding reports it. One
group's own rates (`one_group`) and numbers that are no result of the study
(`not_a_result`) are neither. `how` says what settled it: "rule" (code alone),
"model", "earlier check", or "not settled" (the rule's best reading, which a model
has not looked at yet). Reads and writes nothing.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

from living_evidence.tools.fidelity.numbers import same_number

STATUSES = ("missing", "different", "matched", "one_group", "not_a_result")
NOT_SETTLED = "not settled"


def _value(claim) -> float | None:
    return claim.finding.value if claim.finding else None


def _interval(claim) -> list[float] | None:
    found = claim.finding.ci if claim.finding else None
    return found if found and len(found) == 2 and None not in found else None


def _same_value(number: dict[str, Any], claim) -> bool:
    return same_number(number["value"], _value(claim), percent=bool(number.get("percent")))


def _same_bounds(number: dict[str, Any], claim) -> int:
    """How many bounds of the interval agree; 0 when either has none."""
    interval = _interval(claim)
    if number["low"] is None or interval is None:
        return 0
    return sum(same_number(number[name], bound, percent=bool(number.get("percent")))
               for name, bound in zip(("low", "high"), interval))


def says(number: dict[str, Any], claim) -> bool:
    """Whether a finding holds this number: its value and, when printed, its interval."""
    return _same_value(number, claim) and (number["low"] is None or _same_bounds(number, claim) == 2)


def _words(text: str | None) -> str:
    return re.sub(r"[\W_]+", " ", (text or "").lower()).strip()


def _added_for(number: dict[str, Any], claim) -> bool:
    """A person added this finding from the very sentence the number stands in."""
    if getattr(claim, "added_by_hand", None) is None or not _same_value(number, claim):
        return False
    passage, sentence = _words(claim.finding.quote), _words(number["text"])
    return bool(passage) and (passage in sentence or sentence in passage)


def _settle(number: dict[str, Any], claims: list, answer: dict[str, Any] | None) -> tuple[str, list, str]:
    if number["kind"] == "one_group":
        return "one_group", [], "rule"
    if number["low"] is not None and (same := [c for c in claims if says(number, c)]):
        return "matched", same, "rule"
    if added := [c for c in claims if _added_for(number, c)]:
        return "matched", added, "rule"
    # Value and one bound the same, or both bounds: the same result printed with other numbers.
    if near := [c for c in claims if _same_bounds(number, c) + _same_value(number, c) >= 2]:
        return "different", near, "rule"
    if not claims:
        return "missing", [], "rule"
    by_value = [c for c in claims if _same_value(number, c)
                and (number["low"] is None or _interval(c) is None)]
    if answer is None:
        return ("matched" if by_value else "missing"), by_value, NOT_SETTLED
    how = answer.get("how") or "model"
    if answer.get("is") == "one_group":
        return "one_group", [], how
    if answer.get("is") == "other":
        return "not_a_result", [], how
    named = [c for c in claims if c.claim_id in set(answer.get("claim_ids") or []) and _value(c) is not None]
    if agree := [c for c in named if c in by_value]:
        return "matched", agree, how
    return ("different" if named else "missing"), named, how


def compare(numbers: Iterable[dict[str, Any]], claims: list,
            answers: dict[int, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Each number with its `status`, the `claim_ids` it was tied to, `how` and a `note`.
    `answers`, by number, are what a model said about them; where code can tell, code decides."""
    claims, answers, out = sorted(claims, key=lambda c: c.claim_id), answers or {}, []
    for number in numbers:
        answer = answers.get(number["n"])
        status, tied, how = _settle(number, claims, answer)
        out.append({**number, "status": status, "claim_ids": [c.claim_id for c in tied], "how": how,
                    "note": answer.get("note") if answer and how == (answer.get("how") or "model") else None})
    return out


def matches_by_finding(compared: list[dict[str, Any]], claims: list,
                       kept_for: dict[str, str] | None = None) -> dict[str, dict[str, Any]]:
    """What the abstract says about each finding: "same" with its number, or "different"
    with the number it gives instead. A finding set aside as a repeat (`kept_for`: repeat ->
    finding kept) passes its number on to the finding that was kept."""
    by_id, kept_for = {c.claim_id: c for c in claims}, kept_for or {}
    found: dict[str, dict[str, Any]] = {}
    for number in compared:
        if number["how"] == NOT_SETTLED or number["status"] not in ("matched", "different"):
            continue
        entry = {name: number[name] for name in ("value", "low", "high", "text")}
        for claim_id in number["claim_ids"]:
            kept = by_id.get(kept_for.get(claim_id, claim_id))
            if kept is None or kept.claim_id in kept_for:
                continue
            same = number["status"] == "matched" and (kept.claim_id == claim_id or says(number, kept))
            if same or kept.claim_id not in found:
                found[kept.claim_id] = {"status": "same" if same else "different", **entry}
    return found
