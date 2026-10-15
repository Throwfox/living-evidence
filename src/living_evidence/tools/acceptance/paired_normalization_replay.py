"""Seed an interrupted paired-normalization run from its frozen control arm.

This utility is intentionally narrower than the production semantic cache.
Provisional proposals must not normally cross completed-run boundaries.  A
paired regression is different: the control and intervention arms use the same
frozen inputs, vocabulary, and LLM fallback, and only the upstream deterministic
normalizer differs.  Replaying an exact control-arm fallback decision removes
LLM sampling and cost as confounders.

Only target rows currently marked unreachable/circuit-open are eligible, and
the control row must match claim identity, field path, dimension, and label
hash.  Replayed proposals are re-admitted through the target run's ProposalPool
so collision/quarantine rules are still enforced.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from living_evidence.tools.audit import utc_now, write_artifact
from living_evidence.tools.normalize.governance import (
    DIMENSIONS,
    ProposalPool,
    vocabulary_identity,
)
from living_evidence.tools.normalize.resilience import (
    load_work_ledger,
    save_work_ledger,
)
from living_evidence.tools.normalize.vocab import VOCAB_ROOT, Vocab, normalize_alias

REPLAYABLE_TARGET_DISPOSITIONS = {"unreachable", "circuit_open"}
REPLAYABLE_BASELINE_DISPOSITIONS = {"proposed", "proposal_quarantined"}


def _read_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"expected JSON object: {path}")
    return value


def _read_rows(path: Path) -> list[dict[str, Any]]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise ValueError(f"expected JSON row array: {path}")
    return value


def _row_identity(row: dict[str, Any]) -> tuple[Any, ...]:
    return (
        row.get("claim_id"),
        row.get("claim_identity"),
        row.get("field_path"),
        row.get("dimension"),
        row.get("label_sha256"),
    )


def _source_label(proposal: dict[str, Any], normalized_label: str) -> str:
    sources = proposal.get("source_labels") or []
    for source in sources:
        if isinstance(source, str) and normalize_alias(source) == normalized_label:
            return source
    entry_label = (proposal.get("entry") or {}).get("label")
    if isinstance(entry_label, str) and normalize_alias(entry_label) == normalized_label:
        return entry_label
    raise ValueError(
        f"baseline proposal has no source label matching {normalized_label!r}"
    )


def seed_paired_fallback_replay(
    *,
    target_store: str | Path,
    baseline_field_ledger: str | Path,
    baseline_proposal_pool: str | Path,
    target_field_ledger: str | Path,
    vocab_root: str | Path | None = None,
    apply: bool = False,
) -> dict[str, Any]:
    """Validate and optionally seed exact control-arm proposal decisions."""
    store = Path(target_store)
    baseline_rows = _read_rows(Path(baseline_field_ledger))
    target_rows = _read_rows(Path(target_field_ledger))
    baseline_pool_data = _read_object(Path(baseline_proposal_pool))
    baseline_records = baseline_pool_data.get("records")
    if not isinstance(baseline_records, dict):
        raise ValueError("baseline proposal pool has no records object")

    work_ledger = load_work_ledger(store)
    logical_run_id = work_ledger.get("active_run_id")
    config_fingerprint = work_ledger.get("active_config_fingerprint")
    vocabulary_fingerprint = work_ledger.get("active_vocabulary_fingerprint")
    if not all(isinstance(x, str) and x for x in (
            logical_run_id, config_fingerprint, vocabulary_fingerprint)):
        raise ValueError("target store has no resumable active normalization run")

    target_failures = [
        row for row in target_rows
        if row.get("disposition") in REPLAYABLE_TARGET_DISPOSITIONS
    ]
    if not target_failures:
        raise ValueError("target field ledger has no replayable failures")
    if any(row.get("config_fingerprint") != config_fingerprint
           or row.get("vocabulary_fingerprint") != vocabulary_fingerprint
           for row in target_failures):
        raise ValueError("target failure rows do not match the active run identity")

    baseline_index: dict[tuple[Any, ...], dict[str, Any]] = {}
    duplicate_identities: set[tuple[Any, ...]] = set()
    for row in baseline_rows:
        key = _row_identity(row)
        prior = baseline_index.get(key)
        if prior is not None and (
                prior.get("proposal_id"), prior.get("code"), prior.get("disposition")) != (
                row.get("proposal_id"), row.get("code"), row.get("disposition")):
            duplicate_identities.add(key)
        baseline_index[key] = row
    if duplicate_identities:
        raise ValueError(
            f"baseline contains {len(duplicate_identities)} conflicting exact field identities"
        )

    root = Path(vocab_root) if vocab_root is not None else VOCAB_ROOT
    vocab_id = vocabulary_identity(root, DIMENSIONS)
    if vocab_id["fingerprint"] != vocabulary_fingerprint:
        raise ValueError("current vocabulary does not match the target active run")
    if (baseline_pool_data.get("base_vocabulary") or {}).get("fingerprint") \
            != vocabulary_fingerprint:
        raise ValueError("baseline proposal pool uses a different vocabulary")
    vocabs = {dim: Vocab.load(dim, root=root, read_only=True) for dim in DIMENSIONS}
    target_pool_path = (
        store / "_audit" / "proposal-pools" / f"{logical_run_id}.json"
    )
    target_pool = ProposalPool(
        target_pool_path,
        pool_id=logical_run_id,
        base_vocabulary=vocab_id,
        vocabs=vocabs,
    )

    plan: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for target in target_failures:
        baseline = baseline_index.get(_row_identity(target))
        if baseline is None:
            errors.append({"work_key": target.get("work_key"), "error": "no_exact_baseline_row"})
            continue
        if baseline.get("disposition") not in REPLAYABLE_BASELINE_DISPOSITIONS:
            errors.append({
                "work_key": target.get("work_key"),
                "error": "baseline_disposition_not_replayable",
                "baseline_disposition": baseline.get("disposition"),
            })
            continue
        proposal_id = baseline.get("proposal_id")
        proposal = baseline_records.get(proposal_id)
        if not isinstance(proposal, dict):
            errors.append({
                "work_key": target.get("work_key"),
                "error": "baseline_proposal_missing",
                "baseline_proposal_id": proposal_id,
            })
            continue
        if proposal.get("dimension") != target.get("dimension"):
            errors.append({"work_key": target.get("work_key"), "error": "dimension_mismatch"})
            continue
        try:
            source_label = _source_label(proposal, target.get("normalized_label") or "")
        except ValueError as exc:
            errors.append({"work_key": target.get("work_key"), "error": str(exc)})
            continue
        plan.append({
            "target": target,
            "baseline": baseline,
            "proposal": proposal,
            "source_label": source_label,
        })

    report: dict[str, Any] = {
        "schema_version": 1,
        "created_at": utc_now(),
        "mode": "apply" if apply else "dry_run",
        "target_store": str(store),
        "logical_run_id": logical_run_id,
        "config_fingerprint": config_fingerprint,
        "vocabulary_fingerprint": vocabulary_fingerprint,
        "target_failures": len(target_failures),
        "exact_matches": len(plan),
        "errors": errors,
        "applied": 0,
        "by_baseline_disposition": {
            disposition: sum(item["baseline"].get("disposition") == disposition
                             for item in plan)
            for disposition in sorted(REPLAYABLE_BASELINE_DISPOSITIONS)
        },
    }
    if errors:
        return report
    if not apply:
        return report

    entries = work_ledger["entries"]
    replay_rows: list[dict[str, Any]] = []
    for item in plan:
        target = item["target"]
        baseline = item["baseline"]
        proposal = item["proposal"]
        occurrence = {
            "claim_id": target.get("claim_id"),
            "claim_identity": target.get("claim_identity"),
            "field_path": target.get("field_path"),
            "work_key": target.get("work_key"),
            "label_sha256": target.get("label_sha256"),
            "paired_replay_from_proposal_id": baseline.get("proposal_id"),
        }
        decision_identity = {
            **(proposal.get("decision_identity") or {}),
            "paired_replay": {
                "kind": "frozen_control_fallback",
                "baseline_proposal_id": baseline.get("proposal_id"),
                "baseline_field_disposition": baseline.get("disposition"),
            },
        }
        admitted = target_pool.admit(
            proposal.get("entry") or {},
            dimension=target["dimension"],
            source_label=item["source_label"],
            decision_identity=decision_identity,
            occurrence=occurrence,
        )
        if admitted.get("disposition") not in REPLAYABLE_BASELINE_DISPOSITIONS:
            raise ValueError(
                f"target proposal admission failed for {target.get('work_key')}: {admitted}"
            )
        replacement = {
            **target,
            "recorded_at": utc_now(),
            "disposition": admitted["disposition"],
            "code": admitted["code"],
            "failure": admitted.get("failure"),
            "proposal_id": admitted["proposal_id"],
            "paired_replay": {
                "kind": "frozen_control_fallback",
                "baseline_proposal_id": baseline.get("proposal_id"),
                "baseline_disposition": baseline.get("disposition"),
            },
        }
        entries[target["work_key"]] = {
            key: value for key, value in replacement.items() if key != "reused"
        }
        replay_rows.append({
            "work_key": target.get("work_key"),
            "claim_id": target.get("claim_id"),
            "field_path": target.get("field_path"),
            "dimension": target.get("dimension"),
            "baseline_proposal_id": baseline.get("proposal_id"),
            "target_proposal_id": admitted.get("proposal_id"),
            "target_disposition": admitted.get("disposition"),
            "target_code": admitted.get("code"),
        })

    target_pool.compact()
    save_work_ledger(store, work_ledger)
    report["applied"] = len(replay_rows)
    report["replayed_rows"] = replay_rows
    audit_path = (
        store / "_audit" / "paired-replays" /
        f"{logical_run_id}-{report['created_at'].replace(':', '').replace('-', '')}.json"
    )
    write_artifact(audit_path, report)
    report["audit_path"] = str(audit_path)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target-store", required=True)
    parser.add_argument("--baseline-field-ledger", required=True)
    parser.add_argument("--baseline-proposal-pool", required=True)
    parser.add_argument("--target-field-ledger", required=True)
    parser.add_argument("--vocab-root")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    report = seed_paired_fallback_replay(
        target_store=args.target_store,
        baseline_field_ledger=args.baseline_field_ledger,
        baseline_proposal_pool=args.baseline_proposal_pool,
        target_field_ledger=args.target_field_ledger,
        vocab_root=args.vocab_root,
        apply=args.apply,
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
