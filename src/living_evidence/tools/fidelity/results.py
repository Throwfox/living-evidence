"""The abstract check's saved results, arranged for a person to read: studies worst
first, each with the statements that need a look, the findings they were compared
with, and any note a person left. Reads the project only; calls no model."""
from __future__ import annotations

from pathlib import Path

from living_evidence.tools.fidelity.run import (
    WORST_FIRST, check_is_current, claims_by_study, load_rows)
from living_evidence.tools.review.abstract import load_abstract_reviews, review_key
from living_evidence.tools.schema.mdio import read_node

VERDICT_TEXT = {
    "supported": "supported", "caveat_omitted": "leaves out a caveat", "overclaim": "overclaimed",
    "not_extracted": "not extracted", "words_only": "only in words",
    "not_in_paper": "not in the paper", "unsupported": "not settled", "unjudged": "no verdict",
}
REASON_TEXT = {
    "no_full_text": "No full text.", "no_findings": "Full text, but no findings to compare with.",
    "no_statement": "The abstract states no result.",
    "no_answer": "The model gave no usable answer. Check this study again.",
}


def finding_text(finding) -> str:
    if finding is None:
        return "reported in words"
    if finding.value is None:
        return finding.direction or "reported in words"
    interval = (f" ({finding.ci[0]} to {finding.ci[1]})"
                if finding.ci and len(finding.ci) == 2 else "")
    return f"{finding.effect or ''} {finding.value}{interval}".strip()


def _finding(claim) -> dict:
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


def _statement(raw: dict, claims: dict) -> dict:
    return {
        "text": raw.get("text") or "", "main": raw.get("main") is True, "verdict": raw.get("verdict"),
        "verdict_text": VERDICT_TEXT.get(raw.get("verdict"), "no verdict"),
        "rationale": raw.get("rationale"), "paper_quote": raw.get("paper_quote"),
        "paper_note": raw.get("paper_note"),
        "findings": [_finding(claims[cid]) for cid in raw.get("mapped_claim_ids") or []
                     if cid in claims],
    }


def abstract_results(store_dir) -> dict:
    """Every checked study, worst verdict first; `words_only` lists the studies with a
    result the paper gives only in words, main results first."""
    store = Path(store_dir)
    rows = load_rows(store)
    if not rows:
        return {"studies": [], "counts": {}, "words_only": [], "reviewed": 0, "flagged": 0}
    by_study, reviews = claims_by_study(store), load_abstract_reviews(store)
    from living_evidence.tools.claims.repeats_store import set_aside_claims
    aside = {claim.claim_id: claim for claim in set_aside_claims(store)}
    rank = {verdict: i for i, verdict in enumerate((*WORST_FIRST, "unjudged"))}
    from living_evidence.tools.sources.first_authors import read_first_authors
    authors, studies, counts = read_first_authors(store), [], {}
    for row in rows:
        path = store / "studies" / f"{row.get('study_id')}.json"
        if not path.is_file():
            continue                                  # removed from the project since the check
        study = read_node(path)
        claims = by_study.get(study.study_id, [])
        known = {**aside, **{claim.claim_id: claim for claim in claims}}
        verdict = row.get("verdict") if row.get("verdict") in rank else "unjudged"
        counts[verdict] = counts.get(verdict, 0) + 1
        results, others = [], []
        for raw in row.get("headline_claims") or []:
            # A check from before kinds were kept has only results.
            (results if raw.get("kind", "result") == "result" else others).append(
                _statement(raw, known))
        problems = [s for s in results if s["verdict"] != "supported"]
        problems.sort(key=lambda s: (rank.get(s["verdict"], 99), not s["main"]))
        identifiers = study.identifiers or {}
        studies.append({
            "study_id": study.study_id, "title": study.title or study.study_id, "year": study.year,
            "pmid": identifiers.get("pmid"), "doi": identifiers.get("doi"),
            "first_author": authors.get(str(identifiers.get("pmid"))),
            "verdict": verdict, "verdict_text": VERDICT_TEXT[verdict],
            "reason": REASON_TEXT.get(row.get("reason")) if verdict == "unjudged" else None,
            "checked_at": row.get("checked_at"),
            "changed": not check_is_current(row, study, claims,
                [c for c in aside.values() if c.study_id == study.study_id]),
            "problems": problems, "supported": [s for s in results if s["verdict"] == "supported"],
            "not_results": others, "review": reviews.get(review_key(study)),
        })
    studies.sort(key=lambda s: (rank[s["verdict"]], s["study_id"]))
    words = []
    for study in studies:
        found = [s for s in study["problems"] if s["verdict"] == "words_only"]
        if found:
            words.append({"study_id": study["study_id"], "title": study["title"],
                          "pmid": study["pmid"], "main": any(s["main"] for s in found),
                          "statements": found})
    words.sort(key=lambda w: (not w["main"], w["study_id"]))
    return {"studies": studies, "words_only": words,
            "counts": {v: counts[v] for v in rank if v in counts},
            "reviewed": sum(bool((s["review"] or {}).get("reviewed")) for s in studies),
            "flagged": sum(bool((s["review"] or {}).get("flagged")) for s in studies)}


def study_flags(store_dir) -> dict[str, dict]:
    """The studies a person flagged, for the dashboard: verdict in words and the note."""
    store = Path(store_dir)
    flagged = {key: entry for key, entry in load_abstract_reviews(store).items()
               if entry.get("flagged")}
    if not flagged:
        return {}
    verdicts = {row.get("study_id"): row.get("verdict") for row in load_rows(store)}
    out = {}
    for path in sorted((store / "studies").glob("s_*.json")):
        try:
            study = read_node(path)
        except (OSError, ValueError):
            continue
        entry = flagged.get(review_key(study))
        if entry:
            verdict = verdicts.get(study.study_id, entry.get("verdict"))
            out[study.study_id] = {"verdict": VERDICT_TEXT.get(verdict, "no verdict"),
                                   "note": entry.get("note", "")}
    return out
