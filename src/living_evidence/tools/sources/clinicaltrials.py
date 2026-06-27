"""ClinicalTrials.gov adapter (REST API v2). Injected fetch for tests."""
from __future__ import annotations

import json
import urllib.parse
import urllib.request
from collections.abc import Callable

from living_evidence.tools.sources.records import TrialRecord

_CTGOV = "https://clinicaltrials.gov/api/v2/studies"


def _default_fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=30) as resp:  # noqa: S310
        return resp.read()


def _url(query: str, page_size: int) -> str:
    params = {"query.term": query, "pageSize": str(page_size)}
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
    """
    data = json.loads(fetch(_url(query, page_size)))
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
