"""Cross-source dedup for literature-search's standalone mode.

Rule (from SKILL.md's Phase - Search): primary key PMID, priority order on
collision database > paperclip > pubmed > medline > embase > wos > scopus >
web; secondary key normalized DOI; tertiary >=90% fuzzy title match, flagged
for review rather than auto-discarded.
"""
from __future__ import annotations

import difflib
import re

SOURCE_PRIORITY = (
    "database", "paperclip", "pubmed", "medline", "embase", "wos", "scopus", "web",
)


def _priority(source: str) -> int:
    try:
        return SOURCE_PRIORITY.index(source)
    except ValueError:
        return len(SOURCE_PRIORITY)


def _normalize_doi(doi) -> str | None:
    if not doi:
        return None
    return (
        str(doi).strip().lower()
        .removeprefix("https://doi.org/")
        .removeprefix("doi:")
    )


def _normalize_title(title) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(title or "").lower()).strip()


def _title_similarity(a, b) -> float:
    return difflib.SequenceMatcher(None, _normalize_title(a), _normalize_title(b)).ratio()


def _pmid_of(rec: dict) -> str | None:
    paper_id = rec.get("paper_id", "")
    if isinstance(paper_id, str) and paper_id.startswith("PMID:"):
        return paper_id.split(":", 1)[1]
    pmid = rec.get("pmid")
    return str(pmid) if pmid else None


def _keep_higher_priority(existing: dict, candidate: dict) -> dict:
    return candidate if _priority(candidate.get("source", "")) < _priority(existing.get("source", "")) else existing


def dedup(records: list[dict], *, title_threshold: float = 0.90) -> tuple[list[dict], list[dict]]:
    """Return (deduped, flagged_for_review).

    `flagged_for_review` holds fuzzy-title matches that weren't already merged
    by PMID/DOI - surfaced for human review, never auto-discarded.
    """
    by_pmid: dict[str, dict] = {}
    no_pmid: list[dict] = []
    for rec in records:
        pmid = _pmid_of(rec)
        if not pmid:
            no_pmid.append(rec)
        elif pmid in by_pmid:
            by_pmid[pmid] = _keep_higher_priority(by_pmid[pmid], rec)
        else:
            by_pmid[pmid] = rec

    by_doi: dict[str, dict] = {}
    no_doi: list[dict] = []
    for rec in no_pmid:
        doi = _normalize_doi(rec.get("doi"))
        if not doi:
            no_doi.append(rec)
        elif doi in by_doi:
            by_doi[doi] = _keep_higher_priority(by_doi[doi], rec)
        else:
            by_doi[doi] = rec

    deduped = list(by_pmid.values()) + list(by_doi.values())
    flagged: list[dict] = []

    for rec in no_doi:
        # Compare only against records already accepted into `deduped` - comparing against
        # the rest of `no_doi` too would let two near-duplicates mutually "match" each other
        # before either becomes canonical, flagging both and keeping neither.
        match = next(
            (kept for kept in deduped
             if _title_similarity(rec.get("title", ""), kept.get("title", "")) >= title_threshold),
            None,
        )
        (flagged if match is not None else deduped).append(rec)

    return deduped, flagged
