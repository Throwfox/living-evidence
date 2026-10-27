"""Recover proposal lineage from crash-safe journals without re-normalizing."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from living_evidence.tools.claims.curation import active_claim_paths
from living_evidence.tools.normalize.governance import (
    DIMENSIONS, ProposalPool, load_proposal_records, proposal_integrity,
    vocabulary_identity,
)
from living_evidence.tools.normalize.vocab import Vocab, VocabEntry, normalize_alias


RECOVERY_VERSION = "proposal-lineage-recovery-v1"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _run_id(timestamp: str) -> str:
    try:
        value = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError:
        return "lineage-recovery-" + _hash(timestamp)[:16]
    return "lineage-recovery-" + value.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _hash(value: Any) -> str:
    raw = json.dumps(
        value, sort_keys=True, ensure_ascii=False, default=str,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    tmp.replace(path)


def _dimension(field_path: str) -> str:
    return {
        "population": "populations",
        "intervention": "interventions",
        "comparator": "comparators",
        "outcome": "outcomes",
        "rwe.data_source_name": "data_sources",
    }.get(field_path, "confounders")


def _field_value(claim: dict[str, Any], field_path: str) -> tuple[str | None, str]:
    if field_path in {"population", "intervention", "comparator", "outcome"}:
        facet = claim.get(field_path) or {}
        return facet.get("code"), str(facet.get("label") or "").strip()
    code = (claim.get("codes") or {}).get(field_path)
    if field_path == "rwe.data_source_name":
        return code, str((claim.get("rwe") or {}).get("data_source_name") or "").strip()
    prefix = "rwe.confounders/"
    label = field_path[len(prefix):] if field_path.startswith(prefix) else field_path
    return code, label.strip()


def _effective_code(record: dict[str, Any]) -> str | None:
    if record.get("status") == "quarantined":
        return record.get("resolved_code")
    return (record.get("entry") or {}).get("code")


def _valid(record: dict[str, Any] | None, dimension: str, code: str | None) -> bool:
    return bool(
        record
        and record.get("status") in {"review_pending", "published", "quarantined"}
        and record.get("dimension") == dimension
        and _effective_code(record) == code
    )


def _compacted_records(store: Path) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    root = store / "_audit" / "proposal-pools"
    paths = sorted(
        root.glob("*.json"),
        key=lambda path: (path.stat().st_mtime_ns, path.name),
    )
    for path in paths:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        records.update(payload.get("records") or {})
    return records


def _scientific_payload(claim: dict[str, Any]) -> dict[str, Any]:
    value = deepcopy(claim)
    value.pop("proposal_refs", None)
    return value


def _refresh_completion_gate(store: Path, vocab_root: Path, *,
                             pool_path: Path, run_id: str,
                             receipt_path: Path) -> dict[str, Any]:
    """Recompute the derived gate after lineage repair from its source ledger."""
    completion_path = store / "normalization-completion.json"
    if not completion_path.exists():
        return {"status": "skipped", "reason": "completion_file_missing"}
    try:
        previous = json.loads(completion_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"status": "skipped", "reason": "completion_file_invalid"}

    source_run_id = previous.get("run_id")
    source_ledger = (store / "_audit" / "runs" / str(source_run_id)
                     / "field-ledger.json")
    if not source_ledger.exists():
        candidates = sorted(
            (store / "_audit" / "runs").glob("normalize-*/field-ledger.json"),
            key=lambda path: (path.stat().st_mtime_ns, path.as_posix()),
        )
        if not candidates:
            return {"status": "skipped", "reason": "source_field_ledger_missing"}
        source_ledger = candidates[-1]
        source_run_id = source_ledger.parent.name
    try:
        value = json.loads(source_ledger.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"status": "skipped", "reason": "source_field_ledger_invalid"}
    if not isinstance(value, list):
        return {"status": "skipped", "reason": "source_field_ledger_invalid"}

    field_records = [
        row for row in value
        if isinstance(row, dict)
        and row.get("disposition") != "proposal_integrity_failure"
    ]
    identity = vocabulary_identity(vocab_root)
    vocabs = {
        dimension: Vocab.load(dimension, root=vocab_root, read_only=True)
        for dimension in DIMENSIONS
    }
    pool = ProposalPool(
        pool_path, pool_id=run_id, base_vocabulary=identity, vocabs=vocabs)
    from living_evidence.tools.pipeline.normalize_run import (
        _completion_report, _pending_active_proposal_ids,
    )
    pending_ids = _pending_active_proposal_ids(store, vocab_root, pool)
    persistence_failures = int(
        (previous.get("technical_completion") or {}).get("persistence_failures") or 0)
    completion = _completion_report(
        store, run_id, field_records, persistence_failures,
        quarantined_proposal_ids=pending_ids,
    )
    completion["lineage_recovery"] = {
        "recovery_version": RECOVERY_VERSION,
        "source_completion_run_id": previous.get("run_id"),
        "source_field_ledger": source_ledger.relative_to(store).as_posix(),
        "excluded_resolved_integrity_failures": len(value) - len(field_records),
        "pending_active_proposal_ids": len(pending_ids),
        "receipt_path": receipt_path.relative_to(store).as_posix(),
    }
    _atomic_json(completion_path, completion)
    _atomic_json(receipt_path.parent / f"{run_id}-normalization-completion.json", completion)
    return {
        "status": "refreshed",
        "source_run_id": source_run_id,
        "field_records": len(field_records),
        "excluded_resolved_integrity_failures": len(value) - len(field_records),
        "pending_active_proposal_ids": len(pending_ids),
        "technical_completion_passed": completion["technical_completion"]["passed"],
        "synthesis_readiness_passed": completion["synthesis_readiness"]["passed"],
        "completion_gate_passed": completion["completion_gate"]["passed"],
        "completion_gate_reasons": completion["completion_gate"]["reasons"],
    }


def _reconstructed_record(*, proposal_id: str, dimension: str, code: str,
                          label: str, claim_id: str, field_path: str,
                          vocab_identity: dict[str, Any], timestamp: str
                          ) -> dict[str, Any]:
    entry = VocabEntry(code=code, label=label or code, status="provisional").model_dump()
    occurrence = {
        "claim_id": claim_id,
        "claim_identity": claim_id,
        "field_path": field_path,
        "work_key": _hash({
            "recovery_version": RECOVERY_VERSION,
            "claim_id": claim_id,
            "field_path": field_path,
            "proposal_id": proposal_id,
        }),
        "label_sha256": hashlib.sha256((label or code).encode("utf-8")).hexdigest(),
        "verdict_hash": None,
        "semantic_cache_key": None,
        "semantic_cache_disposition": "lineage_recovery",
    }
    occurrence["occurrence_key"] = _hash({
        key: occurrence.get(key)
        for key in ("claim_identity", "claim_id", "field_path", "work_key")
    })
    return {
        "proposal_id": proposal_id,
        "status": "review_pending",
        "dimension": dimension,
        "source_labels": [label or code],
        "normalized_source_labels": [normalize_alias(label or code)],
        "entry": entry,
        "entry_hash": _hash(entry),
        "decision_identity": {
            "normalizer": {
                "backend": "LineageRecovery",
                "model": None,
                "role": "recovery",
                "prompt_version": None,
                "implementation_identity": RECOVERY_VERSION,
            },
            "prompt_version": None,
            "decision_policy_version": RECOVERY_VERSION,
            "vocabulary_version": vocab_identity.get("version"),
            "vocabulary_fingerprint": vocab_identity.get("fingerprint"),
            "config_fingerprint": None,
            "verdict_hash": None,
            "semantic_cache_key": None,
            "semantic_cache_disposition": "lineage_recovery",
        },
        "reason": "reconstructed_missing_curated_proposal_lineage",
        "resolved_code": None,
        "conflicts": [],
        "created_at": timestamp,
        "updated_at": timestamp,
        "occurrences": [occurrence],
        "occurrence_count": 1,
        "recovery_provenance": {
            "schema_version": 1,
            "recovery_version": RECOVERY_VERSION,
            "source": "active_claim_field",
            "original_model_decision_available": False,
            "claim_id": claim_id,
            "field_path": field_path,
        },
    }


def recover_proposal_lineage(store_dir: str | Path, vocab_root: str | Path, *,
                             apply: bool = False,
                             allow_reconstruct: bool = False,
                             timestamp: str | None = None) -> dict[str, Any]:
    store = Path(store_dir).expanduser().resolve(strict=False)
    vocab_root = Path(vocab_root).expanduser().resolve(strict=False)
    timestamp = timestamp or _now()
    run_id = _run_id(timestamp)
    known = load_proposal_records(store)
    compacted = _compacted_records(store)
    identity = vocabulary_identity(vocab_root)
    vocabs = {
        dimension: Vocab.load(dimension, root=vocab_root, read_only=True)
        for dimension in DIMENSIONS
    }

    by_dimension_code: dict[tuple[str, str | None], dict[str, dict[str, Any]]] = {}
    for proposal_id, record in known.items():
        if record.get("status") not in {"review_pending", "published", "quarantined"}:
            continue
        key = (str(record.get("dimension")), _effective_code(record))
        by_dimension_code.setdefault(key, {})[proposal_id] = record

    claim_payloads: dict[Path, dict[str, Any]] = {}
    relinks: list[dict[str, Any]] = []
    reconstructions: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    journal_materializations: dict[str, dict[str, Any]] = {}

    for path in active_claim_paths(store):
        claim = json.loads(path.read_text(encoding="utf-8"))
        refs = dict(claim.get("proposal_refs") or {})
        changed = False
        for field_path, proposal_id in list(refs.items()):
            dimension = _dimension(field_path)
            code, label = _field_value(claim, field_path)
            if code in vocabs[dimension].entries:
                continue
            record = known.get(proposal_id)
            if _valid(record, dimension, code):
                if proposal_id not in compacted:
                    journal_materializations[proposal_id] = record
                continue

            candidates = by_dimension_code.get((dimension, code), {})
            if len(candidates) == 1:
                target_id, target_record = next(iter(candidates.items()))
                refs[field_path] = target_id
                changed = True
                journal_materializations[target_id] = target_record
                relinks.append({
                    "claim_id": claim.get("claim_id"),
                    "field_path": field_path,
                    "dimension": dimension,
                    "code": code,
                    "from_proposal_id": proposal_id,
                    "to_proposal_id": target_id,
                })
                continue
            if not candidates and allow_reconstruct and code:
                recovered = _reconstructed_record(
                    proposal_id=proposal_id,
                    dimension=dimension,
                    code=code,
                    label=label,
                    claim_id=str(claim.get("claim_id") or ""),
                    field_path=field_path,
                    vocab_identity=identity,
                    timestamp=timestamp,
                )
                journal_materializations[proposal_id] = recovered
                known[proposal_id] = recovered
                reconstructions.append({
                    "claim_id": claim.get("claim_id"),
                    "field_path": field_path,
                    "dimension": dimension,
                    "code": code,
                    "proposal_id": proposal_id,
                    "source_label": label,
                })
                continue
            unresolved.append({
                "claim_id": claim.get("claim_id"),
                "field_path": field_path,
                "dimension": dimension,
                "code": code,
                "proposal_id": proposal_id,
                "candidate_proposal_ids": sorted(candidates),
            })
        if changed:
            updated = deepcopy(claim)
            updated["proposal_refs"] = refs
            if _scientific_payload(updated) != _scientific_payload(claim):
                raise RuntimeError(f"scientific payload changed for {path.name}")
            claim_payloads[path] = updated

    if unresolved:
        raise ValueError(
            f"{len(unresolved)} proposal references remain ambiguous or unreconstructable")

    pool_path = store / "_audit" / "proposal-pools" / f"{run_id}.json"
    receipt_path = store / "_audit" / "lineage-recovery" / f"{run_id}.json"
    pool_payload = {
        "schema_version": 1,
        "pool_id": run_id,
        "created_at": timestamp,
        "updated_at": timestamp,
        "base_vocabulary": identity,
        "recovery_version": RECOVERY_VERSION,
        "records": dict(sorted(journal_materializations.items())),
    }
    receipt: dict[str, Any] = {
        "schema_version": 1,
        "recovery_version": RECOVERY_VERSION,
        "run_id": run_id,
        "created_at": timestamp,
        "applied": bool(apply),
        "store": str(store),
        "vocabulary_identity": identity,
        "pool_path": pool_path.relative_to(store).as_posix(),
        "receipt_path": receipt_path.relative_to(store).as_posix(),
        "counts": {
            "materialized_records": len(journal_materializations),
            "claim_files_changed": len(claim_payloads),
            "references_relinked": len(relinks),
            "records_reconstructed": len(reconstructions),
            "unresolved": len(unresolved),
        },
        "relinks": relinks,
        "reconstructions": reconstructions,
        "scientific_payload_unchanged": True,
    }
    if not apply:
        return receipt

    _atomic_json(pool_path, pool_payload)
    for path, payload in claim_payloads.items():
        _atomic_json(path, payload)
    after = proposal_integrity(store, vocab_root)
    receipt["proposal_integrity_after"] = after
    if not after["passed"]:
        raise RuntimeError(
            f"proposal integrity still has {after['orphan_references']} orphan references")
    receipt["completion_gate_refresh"] = _refresh_completion_gate(
        store, vocab_root, pool_path=pool_path, run_id=run_id,
        receipt_path=receipt_path)
    receipt["completed_at"] = _now()
    _atomic_json(receipt_path, receipt)
    return receipt


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", required=True)
    parser.add_argument("--vocab-root", required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--allow-reconstruct", action="store_true")
    args = parser.parse_args()
    result = recover_proposal_lineage(
        args.store,
        args.vocab_root,
        apply=args.apply,
        allow_reconstruct=args.allow_reconstruct,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
