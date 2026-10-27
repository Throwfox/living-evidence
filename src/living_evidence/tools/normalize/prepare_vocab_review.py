"""Freeze active proposal records and reusable BioPortal history for review."""
from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from living_evidence.tools.claims.curation import active_claim_paths
from living_evidence.tools.normalize.governance import (
    _atomic_json, _hash, load_proposal_records, vocabulary_identity,
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _run_id(timestamp: str) -> str:
    value = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    return "vocab-review-" + value.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _bioportal_history(store: Path) -> tuple[list[dict[str, Any]], int]:
    rows: dict[str, dict[str, Any]] = {}
    files = 0
    for path in sorted((store / "_audit" / "runs").glob(
            "normalize-*/bioportal-lookups.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(payload, list):
            continue
        files += 1
        for row in payload:
            if not isinstance(row, dict):
                continue
            rows.setdefault(_hash(row), row)
    return [rows[key] for key in sorted(rows)], files


def prepare_vocab_review_inputs(
    store_dir: str | Path, vocab_root: str | Path, output_dir: str | Path | None = None,
    *, timestamp: str | None = None,
) -> dict[str, Any]:
    store = Path(store_dir).expanduser().resolve(strict=False)
    vocab_root = Path(vocab_root).expanduser().resolve(strict=False)
    timestamp = timestamp or _now()
    run_id = _run_id(timestamp)
    output = (Path(output_dir).expanduser().resolve(strict=False)
              if output_dir is not None
              else store / "_audit" / "vocabulary-review" / run_id)

    active_refs: Counter[str] = Counter()
    for path in active_claim_paths(store):
        try:
            claim = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        active_refs.update(str(value) for value in
                           (claim.get("proposal_refs") or {}).values())

    known = load_proposal_records(store)
    missing = sorted(proposal_id for proposal_id in active_refs if proposal_id not in known)
    if missing:
        raise ValueError(f"{len(missing)} active proposal references lack records")
    records = {proposal_id: known[proposal_id] for proposal_id in sorted(active_refs)}
    identity = vocabulary_identity(vocab_root)
    pool_path = output / "active-proposal-pool.json"
    history_path = output / "bioportal-lookup-history.json"
    delta_path = output / "active-proposal-delta.json"
    manifest_path = output / "manifest.json"

    history, history_files = _bioportal_history(store)
    proposals = [{
        "proposal_id": proposal_id,
        "dimension": record.get("dimension"),
        "entry": record.get("entry") or {},
        "occurrence_count": active_refs[proposal_id],
        "source_labels": record.get("source_labels") or [],
        "decision_identity": record.get("decision_identity") or {},
    } for proposal_id, record in records.items()
        if record.get("status") == "review_pending"]
    delta_id = "vd_active_" + _hash({
        "base": identity["fingerprint"], "proposals": proposals})[:24]

    _atomic_json(pool_path, {
        "schema_version": 1, "pool_id": run_id,
        "created_at": timestamp, "updated_at": timestamp,
        "base_vocabulary": identity, "records": records,
        "active_reference_counts": dict(sorted(active_refs.items())),
    })
    _atomic_json(history_path, history)
    _atomic_json(delta_path, {
        "schema_version": 1, "delta_id": delta_id,
        "created_at": timestamp, "pool_id": run_id,
        "pool_path": str(pool_path), "base_vocabulary": identity,
        "proposals": proposals,
    })
    statuses = Counter(str(row.get("status") or "missing") for row in records.values())
    dimensions = Counter(str(row.get("dimension") or "missing") for row in records.values())
    manifest = {
        "schema_version": 1, "run_id": run_id, "created_at": timestamp,
        "store": str(store), "vocabulary_identity": identity,
        "active_proposal_ids": len(records),
        "active_proposal_references": sum(active_refs.values()),
        "status_counts": dict(sorted(statuses.items())),
        "dimension_counts": dict(sorted(dimensions.items())),
        "bioportal_history_files": history_files,
        "bioportal_history_records": len(history),
        "paths": {
            "proposal_pool": str(pool_path), "bioportal_history": str(history_path),
            "proposal_delta": str(delta_path),
        },
    }
    _atomic_json(manifest_path, manifest)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", required=True)
    parser.add_argument("--vocab-root", required=True)
    parser.add_argument("--output-dir")
    args = parser.parse_args()
    print(json.dumps(prepare_vocab_review_inputs(
        args.store, args.vocab_root, args.output_dir), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
