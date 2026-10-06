"""Fill missing abstracts from PubMed before standalone screening.

Order: a record's own PMID (paper_id "PMID:..." or `pmid` field); else resolve
its DOI with a `"<doi>"[doi]` esearch. Records that still have no abstract are
left as None, which screen.py routes to human review - never dropped.
Mutates records in place; returns how many were filled.
"""
from __future__ import annotations

import time

from lit_search.dedup import pmid_of
from lit_search.sources import pubmed

NCBI_INTERVAL = 0.34   # 3 req/s without an API key


def backfill_abstracts(records: list[dict], get, get_text, *, api_key: str | None = None, sleep=None) -> int:
    sleep = sleep or time.sleep
    targets: dict[int, str] = {}
    for i, rec in enumerate(records):
        if rec.get("abstract"):
            continue
        pmid = pmid_of(rec)
        if not pmid and rec.get("doi"):
            ids = pubmed.search(f'"{rec["doi"]}"[doi]', get, api_key=api_key, retmax=1)
            sleep(NCBI_INTERVAL)
            pmid = ids[0] if ids else None
        if pmid:
            targets[i] = pmid

    if not targets:
        return 0
    fetched = pubmed.fetch(sorted(set(targets.values())), get_text, api_key=api_key)
    by_pmid = {f["paper_id"].split(":", 1)[1]: f for f in fetched}

    filled = 0
    for i, pmid in targets.items():
        hit = by_pmid.get(pmid)
        if hit and hit.get("abstract"):
            records[i]["abstract"] = hit["abstract"]
            records[i]["abstract_source"] = "pubmed"
            if not records[i].get("pmid"):
                records[i]["pmid"] = pmid
            filled += 1
    return filled
