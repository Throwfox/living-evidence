"""The completeness check's saved results, arranged for a person to read: studies with a
number no finding reports first, each number with its sentence, the findings it was tied
to and any note a person left. Reads the project only; calls no model."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from living_evidence.tools.fidelity.compare import STATUSES
from living_evidence.tools.fidelity.numbers import words_only

STATUS_TEXT = {
    "missing": "no matching finding", "different": "another value", "matched": "matched",
    "one_group": "one group's own number", "not_a_result": "not a result of this study",
}
REASON_TEXT = {
    "no_abstract": "The study has no abstract.",
    "no_number": "The abstract prints no ratio and no difference between groups.",
    "no_answer": "The model has not answered yet for some of its numbers. Check this study again.",
}


def finding_text(finding) -> str:
    if finding is None:
        return "reported in words"
    if finding.value is None:
        return finding.direction or "reported in words"
    interval = (f" ({finding.ci[0]} to {finding.ci[1]})"
                if finding.ci and len(finding.ci) == 2 else "")
    return f"{finding.effect or ''} {finding.value}{interval}".strip()


def number_text(number: dict[str, Any]) -> str:
    """A number of an abstract, as printed: "HR 0.95 (0.85 to 1.06)"."""
    sign = "%" if number.get("percent") else ""
    interval = f" ({number['low']} to {number['high']})" if number.get("low") is not None else ""
    return f"{number.get('measure') or ''} {number['value']}{sign}{interval}".strip()


def finding_brief(claim) -> dict:
    attributes, estimand = claim.estimate_attributes, claim.estimand
    return {
        "claim_id": claim.claim_id, "outcome": claim.outcome.label,
        "population": claim.population.label, "intervention": claim.intervention.label,
        "comparator": claim.comparator.label if claim.comparator else None,
        "result": finding_text(claim.finding),
        "time_frame": ((attributes.time_frame if attributes else None)
                       or (estimand.time_frame if estimand else None)),
        "analysis": attributes.analysis_id if attributes else None,
    }


def completeness_results(store_dir) -> dict:
    """Every checked study, those with a missing number first, then those with another value.

    A number's `needs_look` is False once a person marked it reviewed. Studies without full
    text are counted (`counts["no_full_text"]`) and not listed."""
    from living_evidence.tools.fidelity.run import (
        NOT_CHECKED, _aside_by_study, _reason_not_checked, check_is_current, checked_numbers, claims_by_study, load_rows)
    from living_evidence.tools.file_memory import shared_node
    from living_evidence.tools.review.abstract import load_abstract_reviews, review_key
    from living_evidence.tools.sources.first_authors import read_first_authors
    store = Path(store_dir)
    rows = {row.get("study_id"): row for row in load_rows(store)}
    if not rows:
        return {"studies": [], "counts": {}, "reviewed": 0, "flagged": 0}
    by_study, aside, reviews = claims_by_study(store), _aside_by_study(store), load_abstract_reviews(store)
    authors, studies = read_first_authors(store), []
    counts = {"checked": 0, "numbers": 0, **{status: 0 for status in STATUSES}, "words_only": 0,
              "no_full_text": 0, "to_extract": 0, "to_check": 0}
    for path in sorted((store / "studies").glob("s_*.json")):
        try:
            study = shared_node(path)
        except (OSError, ValueError):
            continue
        claims, others, row = by_study.get(study.study_id, []), aside.get(study.study_id, []), rows.get(study.study_id)
        waits = _reason_not_checked(store, study, claims)
        if waits is not None or row is None or row.get("reason") in NOT_CHECKED:
            counts[waits or "to_check"] += 1
            continue
        numbers = checked_numbers(row, study, claims, others)
        review = reviews.get(review_key(study))
        seen = set((review or {}).get("numbers") or []) if (review or {}).get("reviewed") else set()
        known = {claim.claim_id: claim for claim in (*others, *claims)}
        listed = [{**n, "result": number_text(n), "status_text": STATUS_TEXT[n["status"]],
                   "findings": [finding_brief(known[cid]) for cid in n["claim_ids"] if cid in known],
                   "needs_look": n["status"] in ("missing", "different") and number_text(n) not in seen}
                  for n in numbers]
        by_status = {status: [n for n in listed if n["status"] == status] for status in STATUSES}
        for status, some in by_status.items():
            counts[status] += len(some)
        in_words = words_only(study.body)
        counts["checked"] += 1
        counts["words_only"] += in_words
        reason = ("no_abstract" if not (study.body or "").strip() else
                  "no_number" if not any(by_status[s] for s in ("missing", "different", "matched")) else
                  "no_answer" if row.get("reason") == "no_answer" else None)
        identifiers = study.identifiers or {}
        studies.append({
            "study_id": study.study_id, "title": study.title or study.study_id, "year": study.year,
            "pmid": identifiers.get("pmid"), "doi": identifiers.get("doi"),
            "first_author": authors.get(str(identifiers.get("pmid"))),
            "reason": reason, "reason_text": REASON_TEXT.get(reason), "checked_at": row.get("checked_at"),
            "changed": not check_is_current(row, study, claims, others),
            "numbers": listed, **{status: by_status[status] for status in ("missing", "different", "matched")},
            "one_group": len(by_status["one_group"]), "words_only": in_words, "findings": len(claims),
            "needs_look": any(n["needs_look"] for n in listed), "review": review,
        })
    counts["numbers"] = sum(counts[status] for status in ("matched", "different", "missing"))
    studies.sort(key=lambda s: (not s["missing"], not s["different"], not s["matched"], s["study_id"]))
    return {"studies": studies, "counts": counts,
            "reviewed": sum(bool((s["review"] or {}).get("reviewed")) for s in studies),
            "flagged": sum(bool((s["review"] or {}).get("flagged")) for s in studies)}


def study_flags(store_dir) -> dict[str, dict]:
    """The studies a person flagged, for the dashboard, with the note."""
    from living_evidence.tools.file_memory import shared_node
    from living_evidence.tools.review.abstract import load_abstract_reviews, review_key
    store = Path(store_dir)
    flagged = {key: entry for key, entry in load_abstract_reviews(store).items() if entry.get("flagged")}
    out: dict[str, dict] = {}
    for path in sorted((store / "studies").glob("s_*.json")) if flagged else []:
        try:
            study = shared_node(path)
        except (OSError, ValueError):
            continue
        if entry := flagged.get(review_key(study)):
            out[study.study_id] = {"note": entry.get("note", "")}
    return out
