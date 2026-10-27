"""Consolidate exact same-dimension proposal duplicates with full lineage."""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from living_evidence.tools.claims.curation import active_claim_paths
from living_evidence.tools.normalize.governance import (
    load_proposal_records, proposal_integrity, vocabulary_identity,
)
from living_evidence.tools.normalize.reconcile_existing_vocab import (
    _atomic_json, _field_data, _hash, _refresh_completion, _source_payload,
)
from living_evidence.tools.normalize.vocab_review_triage import canonical_term


MERGE_VERSION = "exact-proposal-duplicate-merge-v1"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _run_id(timestamp: str) -> str:
    value = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    return "proposal-merge-" + value.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _entry_label(record: dict[str, Any]) -> str:
    entry = record.get("entry") or {}
    return str(entry.get("label") or entry.get("code") or "").strip()


def _eligible(record: dict[str, Any]) -> bool:
    entry = record.get("entry") or {}
    return bool(
        record.get("status") == "review_pending"
        and not (record.get("conflicts") or [])
        and not (entry.get("composite") or [])
        and canonical_term(_entry_label(record))
    )


def _dedupe_dicts(values: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_key: dict[str, dict[str, Any]] = {}
    for value in values:
        key = str(value.get("occurrence_key") or _hash(value))
        by_key.setdefault(key, value)
    return [by_key[key] for key in sorted(by_key)]


def _consolidated_leader(
    leader: dict[str, Any], members: list[dict[str, Any]], member_ids: list[str],
    *, timestamp: str,
) -> dict[str, Any]:
    row = deepcopy(leader)
    row["source_labels"] = sorted({
        str(label) for member in members
        for label in (member.get("source_labels") or []) if str(label).strip()
    }, key=str.casefold)
    row["normalized_source_labels"] = sorted({
        str(label) for member in members
        for label in (member.get("normalized_source_labels") or []) if str(label).strip()
    })
    row["occurrences"] = _dedupe_dicts([
        occurrence for member in members
        for occurrence in (member.get("occurrences") or [])
        if isinstance(occurrence, dict)
    ])
    row["occurrence_count"] = len(row["occurrences"])
    row["merged_proposal_ids"] = sorted({
        *(row.get("merged_proposal_ids") or []),
        *(proposal_id for proposal_id in member_ids
          if proposal_id != row.get("proposal_id")),
    })
    row["merge_version"] = MERGE_VERSION
    row["updated_at"] = timestamp
    return row


def merge_duplicate_proposals(
    store_dir: str | Path, vocab_root: str | Path, *, apply: bool = False,
    timestamp: str | None = None,
) -> dict[str, Any]:
    """Merge exact canonical-label duplicates and relink active references.

    Only non-quarantined, conflict-free, non-composite review-pending records
    in the same dimension are eligible. Scientific/source claim content stays
    byte-semantically unchanged; proposal IDs and provisional codes may change.
    """
    store = Path(store_dir).expanduser().resolve(strict=False)
    vocab_root = Path(vocab_root).expanduser().resolve(strict=False)
    timestamp = timestamp or _now()
    run_id = _run_id(timestamp)
    records = load_proposal_records(store)

    claims: dict[Path, dict[str, Any]] = {}
    references: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for path in active_claim_paths(store):
        claim = json.loads(path.read_text(encoding="utf-8"))
        claims[path] = claim
        for field_path, proposal_id in (claim.get("proposal_refs") or {}).items():
            dimension, code, label = _field_data(claim, field_path)
            references[str(proposal_id)].append({
                "path": path, "claim_id": claim.get("claim_id"),
                "field_path": field_path, "dimension": dimension,
                "code": code, "label": label,
            })

    groups: dict[tuple[str, str], list[str]] = defaultdict(list)
    excluded = Counter()
    for proposal_id in sorted(references):
        record = records.get(proposal_id) or {}
        if not _eligible(record):
            excluded[str(record.get("status") or "missing_or_ineligible")] += 1
            continue
        dimension = str(record.get("dimension") or references[proposal_id][0]["dimension"])
        groups[(dimension, canonical_term(_entry_label(record)))].append(proposal_id)

    mappings: dict[str, str] = {}
    leaders: dict[str, dict[str, Any]] = {}
    decisions: list[dict[str, Any]] = []
    for (dimension, term), member_ids in sorted(groups.items()):
        if len(member_ids) < 2:
            continue
        ordered = sorted(member_ids, key=lambda proposal_id: (
            -len(references[proposal_id]),
            -int((records[proposal_id].get("occurrence_count") or 0)),
            proposal_id,
        ))
        leader_id = ordered[0]
        members = [records[proposal_id] for proposal_id in ordered]
        leaders[leader_id] = _consolidated_leader(
            records[leader_id], members, ordered, timestamp=timestamp)
        for proposal_id in ordered[1:]:
            mappings[proposal_id] = leader_id
        decisions.append({
            "dimension": dimension, "canonical_term": term,
            "leader_proposal_id": leader_id,
            "merged_proposal_ids": ordered[1:],
            "active_reference_count": sum(len(references[x]) for x in ordered),
            "leader_code": (records[leader_id].get("entry") or {}).get("code"),
        })

    changed: dict[Path, dict[str, Any]] = {}
    references_relinked = 0
    before_sources = {path.name: _hash(_source_payload(claim))
                      for path, claim in claims.items()}
    for path, original in claims.items():
        claim = deepcopy(original)
        refs = dict(claim.get("proposal_refs") or {})
        codes = dict(claim.get("codes") or {})
        changed_here = False
        for field_path, proposal_id in list(refs.items()):
            leader_id = mappings.get(str(proposal_id))
            if leader_id is None:
                continue
            leader = records[leader_id]
            leader_code = str((leader.get("entry") or {}).get("code") or "")
            refs[field_path] = leader_id
            if field_path in {"population", "intervention", "comparator", "outcome"}:
                facet = dict(claim.get(field_path) or {})
                facet["code"] = leader_code
                claim[field_path] = facet
            else:
                codes[field_path] = leader_code
            references_relinked += 1
            changed_here = True
        if not changed_here:
            continue
        claim["proposal_refs"] = refs
        claim["codes"] = codes
        claim["code_status"] = "provisional"
        if _hash(_source_payload(claim)) != before_sources[path.name]:
            raise RuntimeError(f"scientific/source payload changed for {path.name}")
        changed[path] = claim

    active_ids_before = set(references)
    active_ids_after = active_ids_before - set(mappings)
    receipt_path = store / "_audit" / "vocabulary-reconciliation" / f"{run_id}.json"
    pool_path = store / "_audit" / "proposal-pools" / f"{run_id}.json"
    receipt: dict[str, Any] = {
        "schema_version": 1, "merge_version": MERGE_VERSION,
        "run_id": run_id, "created_at": timestamp, "applied": bool(apply),
        "store": str(store), "vocabulary_identity": vocabulary_identity(vocab_root),
        "receipt_path": receipt_path.relative_to(store).as_posix(),
        "pool_path": pool_path.relative_to(store).as_posix(),
        "counts": {
            "active_proposal_ids_before": len(active_ids_before),
            "eligible_duplicate_groups": len(decisions),
            "duplicate_proposal_ids_merged": len(mappings),
            "active_proposal_ids_projected_after": len(active_ids_after),
            "references_relinked": references_relinked,
            "claim_files_changed": len(changed),
            "excluded_active_proposals": dict(sorted(excluded.items())),
        },
        "decisions": decisions,
        "scientific_source_payload_unchanged": True,
    }
    if not apply:
        return receipt

    completion_path = store / "normalization-completion.json"
    completion_before = json.loads(completion_path.read_text(encoding="utf-8"))
    written: list[Path] = []
    try:
        pool_payload = {
            "schema_version": 1, "pool_id": run_id,
            "created_at": timestamp, "updated_at": timestamp,
            "base_vocabulary": vocabulary_identity(vocab_root),
            "records": leaders,
            "merge_provenance": {
                "merge_version": MERGE_VERSION,
                "mappings": dict(sorted(mappings.items())),
            },
        }
        _atomic_json(pool_path, pool_payload)
        for path, claim in changed.items():
            _atomic_json(path, claim)
            written.append(path)
        integrity = proposal_integrity(store, vocab_root)
        if not integrity["passed"]:
            raise RuntimeError(
                f"proposal integrity has {integrity['orphan_references']} orphan references")
        receipt["proposal_integrity_after"] = integrity
        receipt["completion_gate_refresh"] = _refresh_completion(
            store, vocab_root, run_id=run_id, receipt_path=receipt_path)
        completion = json.loads(completion_path.read_text(encoding="utf-8"))
        completion["proposal_duplicate_merge"] = {
            "merge_version": MERGE_VERSION,
            "pending_active_proposal_ids": receipt["completion_gate_refresh"][
                "pending_active_proposal_ids"],
            "receipt_path": receipt_path.relative_to(store).as_posix(),
        }
        _atomic_json(completion_path, completion)
        _atomic_json(receipt_path.parent / f"{run_id}-normalization-completion.json", completion)
        receipt["completed_at"] = _now()
        _atomic_json(receipt_path, receipt)
    except BaseException:
        for path in written:
            _atomic_json(path, claims[path])
        _atomic_json(completion_path, completion_before)
        if pool_path.exists():
            pool_path.unlink()
        raise
    return receipt


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", required=True)
    parser.add_argument("--vocab-root", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    result = merge_duplicate_proposals(
        args.store, args.vocab_root, apply=args.apply)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
