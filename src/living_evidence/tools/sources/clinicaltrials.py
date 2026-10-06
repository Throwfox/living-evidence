"""ClinicalTrials.gov adapter (REST API v2). Injected fetch for tests."""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from collections.abc import Callable

from living_evidence.tools.sources.records import TrialRecord

_CTGOV = "https://clinicaltrials.gov/api/v2/studies"

# ---- PubMed query -> ClinicalTrials.gov query.term --------------------------
# find/refresh hand the same PubMed-syntax query to both sources, but CT.gov
# rejects any PubMed field tag (HTTP 400 "mismatched input '['"). Filter-tagged
# clauses (publication date, publication type, subset, language) mean nothing
# for a trial registry and are dropped with their connecting operator; topic
# tags ([tiab], [MeSH Terms], ...) are stripped, keeping the term. Only known
# PubMed tags are touched - CT.gov's own AREA[Field] syntax passes through.
_FILTER_TAGS = (r"dp|pdat|edat|crdt|mhda|pt|publication type|sb|subset|la|lang|language|filter")
_TERM_TAGS = (r"tiab|ti|ab|tw|mh|mesh|mesh terms|majr|all|all fields|title/abstract|title|abstract|"
              r"text word|nm|supplementary concept|sh|subheading|au|author")
_MARK = "\x00"
_OPS = r"(?:AND|OR|NOT)"
_FILTER_TERM = re.compile(
    # bare terms must start at a word start - else the match can begin mid-"OR" ("R editorial[pt]")
    rf'(?:"[^"]*"|(?<![^\s(])(?:(?!\b{_OPS}\b)[^\s()\[\]"]+\s+)*[^\s()\[\]"]+)\[(?:{_FILTER_TAGS})\]', re.I)
_TERM_TAG = re.compile(rf"\[(?:{_TERM_TAGS})(?::noexp)?\]", re.I)
_RANGE = re.compile(rf"{_MARK}\s*:\s*{_MARK}")
# A filter-only group / bare marker, plus the operator(s) that connected it.
_FILTER_GROUP = re.compile(rf"(?:\s*\b(?:AND|OR)\b)?(?:\s*\bNOT\b)?\s*\((?:\s|{_MARK}|:|\b{_OPS}\b)*\)")
_BARE_MARK = re.compile(rf"(?:\s*\b(?:AND|OR)\b)?(?:\s*\bNOT\b)?\s*{_MARK}")
_TIDY = [
    (re.compile(r"\(\s*\)"), ""),
    (re.compile(r"\(\s*(?:AND|OR)\s+"), "("),
    (re.compile(rf"\s+{_OPS}\s*\)"), ")"),
    (re.compile(r"\b(AND|OR)(?:\s+(?:AND|OR)\b)+"), r"\1"),
    (re.compile(r"^\s*(?:AND|OR)\s+"), ""),
    (re.compile(rf"\s+{_OPS}\s*$"), ""),
    (re.compile(r"\s{2,}"), " "),
]


def ctgov_term(query: str) -> str:
    """Translate a PubMed-syntax query into a ClinicalTrials.gov `query.term`."""
    q = _RANGE.sub(_MARK, _FILTER_TERM.sub(_MARK, query))
    prev = None
    while prev != q:
        prev = q
        q = _FILTER_GROUP.sub("", q)
    q = _BARE_MARK.sub("", q)
    q = _TERM_TAG.sub("", q)
    prev = None
    while prev != q:
        prev = q
        for pattern, repl in _TIDY:
            q = pattern.sub(repl, q)
    return q.strip()


def _default_fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=30) as resp:  # noqa: S310
        return resp.read()


def _url(term: str, page_size: int) -> str:
    params = {"query.term": term, "pageSize": str(page_size)}
    return f"{_CTGOV}?{urllib.parse.urlencode(params)}"


def _year(date_str: str | None) -> int | None:
    if not date_str:
        return None
    head = date_str[:4]
    return int(head) if head.isdigit() else None


def search_clinicaltrials(query: str, page_size: int = 50,
                          fetch: Callable[[str], bytes] = _default_fetch) -> list[TrialRecord]:
    """Search ClinicalTrials.gov v2 and return normalized TrialRecords.

    Only RESULT/DERIVED reference PMIDs are kept (the trial's own result papers);
    BACKGROUND references are dropped — they are unrelated context and caused the
    P1 conflation bug when glued onto a node.

    `query` may be PubMed syntax (it's the same query find sends to PubMed); it
    is translated with `ctgov_term`. If nothing but filters remains, no call is
    made - an empty query.term would return every trial in the registry.
    """
    term = ctgov_term(query)
    if not term:
        return []
    data = json.loads(fetch(_url(term, page_size)))
    trials: list[TrialRecord] = []
    for study in data.get("studies", []):
        proto = study.get("protocolSection", {})
        ident = proto.get("identificationModule", {})
        status = proto.get("statusModule", {})
        refs = proto.get("referencesModule", {}).get("references", [])
        nct = ident.get("nctId")
        if not nct:
            continue
        result_pmids = [
            r["pmid"] for r in refs
            if r.get("pmid") and r.get("type") in ("RESULT", "DERIVED")
        ]
        trials.append(TrialRecord(
            nct=nct, title=ident.get("briefTitle"),
            status=status.get("overallStatus"),
            start_year=_year(status.get("startDateStruct", {}).get("date")),
            result_pmids=result_pmids,
        ))
    return trials
