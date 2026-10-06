"""Cluster SourceRecords into one Study node each, preserving lineage in `sources`."""
from __future__ import annotations

import hashlib
import re

from living_evidence.tools.schema.models import (
    LifecycleStatus, Provenance, SourceMember, Study, TrialRef,
)
from living_evidence.tools.sources.design import classify_study
from living_evidence.tools.sources.records import SourceRecord

# highest tier first
_VENUE_RANK = [
    "peer-reviewed-journal", "preprint", "trial-registry",
    "conference-abstract", "secondary-reanalysis",
]


def _norm_doi(doi: str | None) -> str | None:
    return doi.strip().lower() if doi else None


def _norm_title_year(title: str | None, year: int | None) -> str | None:
    if not title or year is None:
        return None
    t = re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()
    return f"{t}|{year}" if t else None


def _keys(r: SourceRecord) -> list[str]:
    out = []
    if (d := _norm_doi(r.doi)):
        out.append(f"doi:{d}")
    if r.pmid and r.pmid.strip():
        out.append(f"pmid:{r.pmid.strip()}")
    if (ty := _norm_title_year(r.title, r.year)):
        out.append(f"ty:{ty}")
    return out


def _highest_venue(venues: list[str]) -> str:
    for v in _VENUE_RANK:
        if v in venues:
            return v
    return venues[0] if venues else "secondary-reanalysis"


def _keyless_seed(members: list[SourceRecord]) -> str:
    """Deterministic seed for a cluster with no doi/pmid/title+year keys.

    Hash the members' (source, raw_id, title) so re-ingesting the same records
    yields the same study_id (idempotent), independent of object identity/order.
    """
    parts = sorted(f"{m.source}|{m.raw_id or ''}|{m.title or ''}" for m in members)
    return "keyless:" + hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]


def dedup_to_studies(records: list[SourceRecord], *, query: str | None = None,
                     retrieved_at: str | None = None,
                     audit: list[dict] | None = None) -> list[Study]:
    """Union records sharing any normalized key into one Study each."""
    parent = list(range(len(records)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        parent[find(i)] = find(j)

    key_owner: dict[str, int] = {}
    for i, r in enumerate(records):
        for k in _keys(r):
            if k in key_owner:
                union(i, key_owner[k])
            else:
                key_owner[k] = i

    clusters: dict[int, list[SourceRecord]] = {}
    for i, r in enumerate(records):
        clusters.setdefault(find(i), []).append(r)

    studies: list[Study] = []
    for members in clusters.values():
        cluster_keys = sorted({k for m in members for k in _keys(m)})
        seed = next((k for k in cluster_keys if k.startswith("doi:")), None) \
            or next((k for k in cluster_keys if k.startswith("pmid:")), None) \
            or (cluster_keys[0] if cluster_keys else _keyless_seed(members))
        study_id = "s_" + hashlib.sha1(seed.encode()).hexdigest()[:10]

        identifiers: dict[str, str] = {}
        for m in members:
            if m.pmid and "pmid" not in identifiers:
                identifiers["pmid"] = m.pmid
            if m.doi and "doi" not in identifiers:
                identifiers["doi"] = _norm_doi(m.doi)

        sources = [SourceMember(source=m.source, venue_type=m.venue_type,
                                id=(m.raw_id or ""), date=(str(m.year) if m.year else None))
                   for m in members]
        nct_refs = sorted({n for m in members for n in (m.nct_refs or [])})
        trials = [TrialRef(nct=n, relation="declared_by_pub") for n in nct_refs]
        venue_type = _highest_venue([m.venue_type for m in members])
        title = next((m.title for m in members if m.title), None)
        year = next((m.year for m in members if m.year is not None), None)
        pub_types = sorted({pt for m in members for pt in (m.pub_types or [])})
        result = classify_study(pub_types, title)
        study_class, study_design, design_code = result if result is not None else (None, None, None)

        studies.append(Study(
            study_id=study_id, venue_type=venue_type, identifiers=identifiers,
            sources=sources, trials=trials, title=title, year=year,
            pub_types=pub_types, study_class=study_class, study_design=study_design,
            design_code=design_code,
            provenance=Provenance(
                retrieved_at=retrieved_at,
                retrieval_query=query or None,
                retrieval_sources=sorted({m.source for m in members}),
            ),
            lifecycle_status=LifecycleStatus.found,
        ))
        if audit is not None:
            key_counts = {k: sum(k in _keys(m) for m in members) for k in cluster_keys}
            for member in members:
                member_shared = [k for k in _keys(member) if key_counts.get(k, 0) > 1]
                reason = (f"merged_by:{member_shared[0]}"
                          if len(members) > 1 and member_shared else "unique_record")
                audit.append({
                    "source": member.source,
                    "source_id": member.raw_id or member.pmid or member.doi,
                    "keys": _keys(member),
                    "study_id": study_id,
                    "deduplication_reason": reason,
                    "cluster_size": len(members),
                })
    return studies
