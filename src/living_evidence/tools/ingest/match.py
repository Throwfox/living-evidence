"""Match a dropped PDF's text to a store study_id (deterministic, no LLM).

Order: DOI-in-text -> PMID-in-text -> the title printed near the start. A title is only a
suggestion, for a person to confirm. Pure functions; store I/O lives in run.py.
"""
from __future__ import annotations

import difflib
import re
import unicodedata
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


_REFERENCE_LIST = re.compile(
    r"(?:^|[\n\f])[ \t]*(?:references|reference list|bibliography|literature cited)\b", re.I)


def identifier_header(text: str, limit: int = 8000) -> str:
    """The first two pages, at most `limit` characters and never past the start
    of a reference list, so references cannot drive exact matching.

    One page of at most 5,000 characters missed real articles: a journal prints
    the DOI in the first page's footer, which comes after 5,000 characters of a
    two-column page, and some PDFs begin with a short page before the article's
    first page. Of 37 PDFs uploaded on 2026-12-18, 30 matched before and 37
    after, none to a wrong study.
    """
    value = text or ""
    first = value.find("\f")
    second = value.find("\f", first + 1) if first >= 0 else -1
    header = value[:second] if 0 <= second < limit else value[:limit]
    references = _REFERENCE_LIST.search(header)
    return header[:references.start()] if references else header


_BROKEN = re.compile(r"[-\u00ad\u2010\u2011]\s*\n\s*|\u00ad")      # a word broken over two lines
_SHORTEST_TITLE = 20                                             # letters; "Reply" is not a match


def _words(value: str) -> list[str]:
    """Lower-case words without accents, ligatures or line breaks inside a word."""
    joined = _BROKEN.sub("", value or "")
    plain = "".join(c for c in unicodedata.normalize("NFKD", joined) if not unicodedata.combining(c))
    return re.findall(r"[a-z0-9]+", plain.casefold())


def _title_scores(header: str, titles: dict[str, str]) -> dict[str, float]:
    """How much of each title the header prints, in one place: 1.0 for a title printed in full.

    Counting a title's letters wherever they occur in the page gave more than 0.85 to some
    twenty studies for every PDF of a project about one subject. Of 52 uploaded PDFs read
    without their DOI and PMID, that way matched none to one study. This one matched all 58
    PDFs on hand to their own study, and none to another when their own was left out."""
    printed = _words(header)
    letters = "".join(printed)
    words = {sid: _words(title) for sid, title in titles.items()}
    words = {sid: w for sid, w in words.items() if len("".join(w)) >= _SHORTEST_TITLE}
    full = {sid: "".join(w) for sid, w in words.items() if "".join(w) in letters}
    # "X and cancer" is printed wherever "X and cancer in adults" is.
    full = {sid: own for sid, own in full.items() if not any(own != other and own in other for other in full.values())}
    if full:
        return dict.fromkeys(full, 1.0)
    scores = {}
    page = difflib.SequenceMatcher(None, [], printed, autojunk=False)
    for sid, title in words.items():
        page.set_seq1(title)
        start = page.find_longest_match(0, len(title), 0, len(printed))
        if start.size < 3:
            continue
        first = max(0, start.b - start.a - 3)
        near = difflib.SequenceMatcher(None, title, printed[first:first + len(title) + 6], autojunk=False)
        scores[sid] = min(0.99, sum(block.size for block in near.get_matching_blocks()) / len(title))
    return scores


def match_study(text, studies, *, title_threshold: float = 0.90,
                margin: float = 0.10) -> MatchResult:
    """studies: list of (study_id, identifiers_dict, title)."""
    by_doi: dict[str, list[str]] = {}
    by_pmid: dict[str, list[str]] = {}
    for sid, ident, _ in studies:
        if ident.get("doi"):
            normalized = extract_dois(str(ident.get("doi")))
            if normalized:
                by_doi.setdefault(normalized[0], []).append(sid)
        if ident.get("pmid"):
            stored = re.search(r"\d{7,9}", str(ident.get("pmid")))
            if stored:
                by_pmid.setdefault(stored.group(0), []).append(sid)

    header = identifier_header(text)
    doi_hits = list(dict.fromkeys(
        sid for doi in extract_dois(header) for sid in by_doi.get(doi, [])))
    pmid_hits = list(dict.fromkeys(
        sid for pmid in extract_pmids(header) for sid in by_pmid.get(pmid, [])))
    exact_hits = list(dict.fromkeys([*doi_hits, *pmid_hits]))
    if len(exact_hits) == 1:
        return MatchResult(exact_hits[0], "doi" if doi_hits else "pmid", 1.0)
    if len(exact_hits) > 1:
        return MatchResult(None, None, 1.0,
                           candidates=[(sid, 1.0) for sid in exact_hits])

    scores = _title_scores(header, {sid: title for sid, _, title in studies if title})
    scored = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    if not scored:
        return MatchResult(None, None, 0.0)
    top_sid, top = scored[0]
    second = scored[1][1] if len(scored) > 1 else 0.0
    if top < title_threshold:
        return MatchResult(None, None, top)
    if top - second >= margin:
        return MatchResult(top_sid, "title", top)
    return MatchResult(None, None, top,
                       candidates=[s for s in scored if s[1] >= title_threshold])


def other_dois(text: str, doi: str | None) -> list[str]:
    """The DOIs a PDF prints near its start when the study's own is not among them: a sign of a
    comment on the paper, or of another version of it."""
    own = extract_dois(str(doi or ""))
    printed = extract_dois(identifier_header(text))
    return [] if own and own[0] in printed else printed
