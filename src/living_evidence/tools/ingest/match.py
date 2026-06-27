"""Match a dropped PDF's text to a store study_id (deterministic, no LLM).

Order: DOI-in-text -> PMID-in-text -> fuzzy title containment. Pure functions;
store I/O lives in run.py.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field

_DOI_RE = re.compile(r"10\.\d{4,9}/[-._;()/:a-z0-9]+", re.I)
_PMID_RE = re.compile(r"PMID:?\s*(\d{7,9})", re.I)
_TRAIL = ".,;:)]}>"          # punctuation PDF text often appends to a DOI


def extract_dois(text: str) -> list[str]:
    out, seen = [], set()
    for m in _DOI_RE.finditer(text or ""):
        d = m.group(0).rstrip(_TRAIL).lower()
        if d not in seen:
            seen.add(d)
            out.append(d)
    return out


def extract_pmids(text: str) -> list[str]:
    out, seen = [], set()
    for m in _PMID_RE.finditer(text or ""):
        p = m.group(1)
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


@dataclass
class MatchResult:
    study_id: str | None
    method: str | None                              # 'doi' | 'pmid' | 'title' | None
    score: float
    candidates: list = field(default_factory=list)  # [(study_id, ratio)] when ambiguous


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def _first_page(text: str, limit: int = 3000) -> str:
    ff = (text or "").find("\f")
    head = text[:ff] if 0 <= ff < limit else (text or "")[:limit]
    return _norm(head)


def _containment(title_n: str, page_n: str) -> float:
    """Fraction of the (normalized) title found, in order, in the page text."""
    if not title_n:
        return 0.0
    sm = difflib.SequenceMatcher(None, title_n, page_n, autojunk=False)
    matched = sum(b.size for b in sm.get_matching_blocks())
    return matched / len(title_n)


def match_study(text, studies, *, title_threshold: float = 0.85,
                margin: float = 0.10) -> MatchResult:
    """studies: list of (study_id, identifiers_dict, title)."""
    by_doi = {(ident.get("doi") or "").lower(): sid
              for sid, ident, _ in studies if ident.get("doi")}
    by_pmid = {str(ident.get("pmid")): sid
               for sid, ident, _ in studies if ident.get("pmid")}

    for d in extract_dois(text):
        if d in by_doi:
            return MatchResult(by_doi[d], "doi", 1.0)
    for p in extract_pmids(text):
        if p in by_pmid:
            return MatchResult(by_pmid[p], "pmid", 1.0)

    page = _first_page(text)
    scored = sorted(
        ((sid, _containment(_norm(title), page)) for sid, _, title in studies if title),
        key=lambda t: t[1], reverse=True)
    if not scored:
        return MatchResult(None, None, 0.0)
    top_sid, top = scored[0]
    second = scored[1][1] if len(scored) > 1 else 0.0
    if top >= title_threshold and (top - second) >= margin:
        return MatchResult(top_sid, "title", top)
    if top >= title_threshold:
        return MatchResult(None, None, top,
                           candidates=[s for s in scored if s[1] >= title_threshold])
    return MatchResult(None, None, top)
