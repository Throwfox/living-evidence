"""Build resumable BioPortal evidence for normalization vocabulary review.

The command reuses a completed normalization run's ``bioportal-lookups.json``.
It submits an additional exact-match query only for proposal labels whose
historical disposition was ``found_no_overlap``.  Results are checkpointed so
interrupted runs resume without repeating completed BioPortal requests.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import tempfile
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from living_evidence.agent.bioportal import BioPortalCrosswalkClient
from living_evidence.tools.normalize.crosswalk import (
    CrosswalkNotConfigured,
    CrosswalkUnreachable,
    DEFAULT_ONTOLOGIES,
)


def _normalized(value: str | None) -> str:
    return " ".join(str(value or "").casefold().split())


_DASHES = str.maketrans({
    "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "―": "-", "−": "-",
    "“": '"', "”": '"', "„": '"', "‟": '"', "«": '"', "»": '"',
    "‘": "'", "’": "'", "‚": "'", "‛": "'",
})
_SAFE_SEPARATORS = re.compile(r"[\s_\-–—‐‑‒―/\\.,;:'\"`()\[\]{}]+")


def _conservative_canonical(value: str | None) -> str:
    """Normalize formatting-only differences while retaining semantic symbols.

    Digits, letters, percent signs, plus signs, and comparison operators remain
    visible.  This keeps clinically meaningful polarity, ranges, thresholds,
    and units available to the equality check.
    """
    text = unicodedata.normalize("NFKC", str(value or "")).translate(_DASHES)
    text = _SAFE_SEPARATORS.sub(" ", text.casefold())
    return " ".join(text.split())


def _proposal_labels(proposal: dict) -> list[str]:
    labels = [str(x).strip() for x in (proposal.get("source_labels") or [])
              if str(x).strip()]
    if not labels:
        label = str((proposal.get("entry") or {}).get("label") or "").strip()
        if label:
            labels.append(label)
    return labels


def _canonical_concept_matches(proposal: dict, concepts: list[dict]) -> list[dict]:
    """Return concepts equal to a source label after safe canonicalization."""
    source = {_conservative_canonical(x) for x in _proposal_labels(proposal)}
    source.discard("")
    matches: dict[str, dict] = {}
    for concept in concepts:
        if concept.get("obsolete"):
            continue
        labels = [concept.get("pref_label"), *(concept.get("synonyms") or [])]
        candidates = {_conservative_canonical(x) for x in labels if x}
        if source.intersection(candidates):
            key = f"{concept.get('ontology', '')}:{concept.get('code', '')}"
            matches[key] = concept
    return list(matches.values())


def _one_semantic_concept(concepts: list[dict]) -> bool:
    """Return true when matched records resolve to one conservative meaning."""
    if len(concepts) <= 1:
        return bool(concepts)
    preferred = {_conservative_canonical(x.get("pref_label")) for x in concepts}
    preferred.discard("")
    if len(preferred) == 1:
        return True
    cuis = [set(str(x) for x in (concept.get("cui") or []) if str(x))
            for concept in concepts]
    nonempty = [values for values in cuis if values]
    return len(nonempty) == len(concepts) and bool(set.intersection(*nonempty))


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp",
                                    dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def _history_index(history: list[dict]) -> dict[tuple[str, str], list[dict]]:
    index: dict[tuple[str, str], list[dict]] = {}
    for item in history:
        key = (str(item.get("dimension") or ""),
               _conservative_canonical(item.get("label")))
        index.setdefault(key, []).append(item)
    return index


def _historical_evidence(proposal: dict, index: dict) -> dict:
    dimension = str(proposal.get("dimension") or "")
    labels = proposal.get("source_labels") or []
    if not labels:
        labels = [(proposal.get("entry") or {}).get("label")]
    matches: list[dict] = []
    for label in labels:
        matches.extend(index.get((dimension, _conservative_canonical(label)), []))

    dispositions = sorted({str(x.get("final_disposition") or "") for x in matches
                           if x.get("final_disposition")})
    ids: dict[str, list[str]] = {}
    for item in matches:
        for ontology, code in (item.get("verified_ids") or {}).items():
            if code and code not in ids.setdefault(str(ontology), []):
                ids[str(ontology)].append(str(code))
    return {
        "matched_history_records": len(matches),
        "historical_dispositions": dispositions,
        "historical_verified_ids": ids,
    }


def _query_label(proposal: dict) -> str:
    labels = [str(x).strip() for x in (proposal.get("source_labels") or []) if str(x).strip()]
    if labels:
        return labels[0]
    return str((proposal.get("entry") or {}).get("label") or "").strip()


def _tier(proposal: dict, history: dict, exact: dict,
          historical_concepts: list[dict] | None = None) -> tuple[str, str]:
    if proposal.get("status") == "exact_reused":
        return "local_exact_reuse", "The frozen pipeline already reused an existing local concept exactly."
    concepts = exact.get("concepts") or []
    current = [x for x in concepts if not x.get("obsolete")]
    historical_current = [x for x in (historical_concepts or [])
                          if not x.get("obsolete")]
    composite = bool((proposal.get("entry") or {}).get("composite"))
    if current:
        labels = {_normalized(x.get("pref_label")) for x in current if x.get("pref_label")}
        if len(labels) <= 1 and not composite:
            return (
                "bioportal_exact_quick_review",
                "BioPortal returned a current exact match for the source label. Confirm dimension and local code.",
            )
    canonical = _canonical_concept_matches(
        proposal, [*current, *historical_current])
    if canonical and _one_semantic_concept(canonical) and not composite:
        return (
            "bioportal_canonical_quick_review",
            "A source label matched a BioPortal preferred label or synonym after formatting-only canonicalization.",
        )
    if current:
        return (
            "bioportal_exact_expert_review",
            "BioPortal returned exact matches with multiple preferred labels or a composite proposal.",
        )
    if history.get("historical_verified_ids"):
        return (
            "bioportal_related_expert_review",
            "The prior BioPortal search found external concepts without an exact label match or local crosswalk overlap.",
        )
    if "valid_no_match" in history.get("historical_dispositions", []):
        return "bioportal_no_result", "The prior reachable BioPortal search returned no concept."
    return "bioportal_evidence_unavailable", "No reusable BioPortal evidence was recorded for this proposal."


def enrich(*, proposal_pool: Path, lookup_audit: Path, output: Path,
           api_key: str, ontologies: tuple[str, ...] = DEFAULT_ONTOLOGIES,
           workers: int = 4) -> dict:
    pool = _load(proposal_pool)
    history = _load(lookup_audit)
    index = _history_index(history)
    records = list((pool.get("records") or {}).values())

    existing: dict[str, Any] = {}
    concept_cache: dict[str, Any] = {}
    if output.exists():
        previous = _load(output)
        existing = {
            key: value
            for key, value in (previous.get("exact_query_cache") or {}).items()
            if value.get("status") not in {"unreachable", "not_configured"}
        }
        concept_cache = {
            key: value
            for key, value in (previous.get("concept_metadata_cache") or {}).items()
            if value.get("status") not in {"unreachable", "not_configured"}
        }

    work: dict[str, str] = {}
    per_proposal: dict[str, dict] = {}
    for proposal in records:
        proposal_id = str(proposal.get("proposal_id") or "")
        historical = _historical_evidence(proposal, index)
        label = _query_label(proposal)
        cache_key = f"{proposal.get('dimension', '')}|{_normalized(label)}"
        should_query = (
            proposal.get("status") not in {"exact_reused", "quarantined"}
            and "found_no_overlap" in historical["historical_dispositions"]
            and bool(label)
        )
        if should_query and cache_key not in existing:
            work[cache_key] = label
        per_proposal[proposal_id] = {
            "proposal_id": proposal_id,
            "dimension": proposal.get("dimension"),
            "query_label": label,
            **historical,
            "exact_query_cache_key": cache_key if should_query else None,
        }

    client = BioPortalCrosswalkClient(api_key)

    def run_one(item: tuple[str, str]) -> tuple[str, dict]:
        key, label = item
        try:
            concepts = client.search(label, ontologies, require_exact_match=True, pagesize=50)
            return key, {"status": "exact_match" if concepts else "no_exact_match",
                         "concepts": concepts}
        except CrosswalkNotConfigured as exc:
            return key, {"status": "not_configured", "concepts": [], "error": str(exc)}
        except CrosswalkUnreachable as exc:
            return key, {"status": "unreachable", "concepts": [], "error": str(exc)}

    completed = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as executor:
        futures = {executor.submit(run_one, item): item[0] for item in work.items()}
        for future in as_completed(futures):
            key, result = future.result()
            existing[key] = result
            completed += 1
            if completed % 25 == 0:
                _write_atomic(output, {
                    "ontologies": list(ontologies),
                    "exact_query_cache": existing,
                    "concept_metadata_cache": concept_cache,
                    "records": per_proposal,
                    "status": "in_progress",
                })

    metadata_work: dict[str, tuple[str, str]] = {}
    for row in per_proposal.values():
        for ontology, codes in (row.get("historical_verified_ids") or {}).items():
            for code in codes:
                key = f"{str(ontology).upper()}:{code}"
                if key not in concept_cache:
                    metadata_work[key] = (str(ontology), str(code))

    def get_one(item: tuple[str, tuple[str, str]]) -> tuple[str, dict]:
        key, (ontology, code) = item
        try:
            concept = client.get_concept(ontology, code)
            return key, {"status": "found" if concept else "not_found",
                         "concept": concept}
        except CrosswalkNotConfigured as exc:
            return key, {"status": "not_configured", "concept": None,
                         "error": str(exc)}
        except CrosswalkUnreachable as exc:
            return key, {"status": "unreachable", "concept": None,
                         "error": str(exc)}

    metadata_completed = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as executor:
        futures = {executor.submit(get_one, item): item[0]
                   for item in metadata_work.items()}
        for future in as_completed(futures):
            key, result = future.result()
            concept_cache[key] = result
            metadata_completed += 1
            if metadata_completed % 25 == 0:
                _write_atomic(output, {
                    "ontologies": list(ontologies),
                    "exact_query_cache": existing,
                    "concept_metadata_cache": concept_cache,
                    "records": per_proposal,
                    "status": "in_progress",
                })

    tiers: dict[str, int] = {}
    for proposal in records:
        proposal_id = str(proposal.get("proposal_id") or "")
        row = per_proposal[proposal_id]
        exact = existing.get(row.get("exact_query_cache_key"), {
            "status": "not_queried", "concepts": []})
        historical_concepts = []
        for ontology, codes in (row.get("historical_verified_ids") or {}).items():
            for code in codes:
                cached = concept_cache.get(f"{str(ontology).upper()}:{code}") or {}
                if cached.get("status") == "found" and cached.get("concept"):
                    historical_concepts.append(cached["concept"])
        tier, basis = _tier(proposal, row, exact, historical_concepts)
        row["exact_search"] = exact
        row["historical_concepts"] = historical_concepts
        row["canonical_matches"] = _canonical_concept_matches(
            proposal, [*(exact.get("concepts") or []), *historical_concepts])
        row["review_tier"] = tier
        row["review_tier_basis"] = basis
        tiers[tier] = tiers.get(tier, 0) + 1

    result = {
        "ontologies": list(ontologies),
        "source_proposal_pool": str(proposal_pool),
        "source_lookup_audit": str(lookup_audit),
        "proposal_count": len(records),
        "historical_audit_count": len(history),
        "new_exact_queries": completed,
        "new_concept_metadata_queries": metadata_completed,
        "review_tiers": tiers,
        "exact_query_cache": existing,
        "concept_metadata_cache": concept_cache,
        "records": per_proposal,
        "status": "complete",
    }
    _write_atomic(output, result)
    return result


def _configured_key(config_path: Path) -> str:
    from living_evidence.tools.config import load_config
    return str(load_config(config_path).get("bioportal_api_key") or "")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--proposal-pool", type=Path, required=True)
    parser.add_argument("--lookup-audit", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args(argv)
    result = enrich(
        proposal_pool=args.proposal_pool,
        lookup_audit=args.lookup_audit,
        output=args.output,
        api_key=_configured_key(args.config),
        workers=args.workers,
    )
    print(json.dumps({
        "proposal_count": result["proposal_count"],
        "historical_audit_count": result["historical_audit_count"],
        "new_exact_queries": result["new_exact_queries"],
        "new_concept_metadata_queries": result["new_concept_metadata_queries"],
        "review_tiers": result["review_tiers"],
        "output": str(args.output),
    }, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
