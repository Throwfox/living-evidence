"""Resolve active proposal references by exact matching to the frozen vocabulary."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from living_evidence.tools.claims.curation import active_claim_paths
from living_evidence.tools.normalize.governance import (
    DIMENSIONS, ProposalPool, load_proposal_records, proposal_integrity,
    vocabulary_identity,
)
from living_evidence.tools.normalize.vocab import Vocab


RECONCILIATION_VERSION = "existing-vocabulary-reconciliation-v1"
_FACETS = {
    "population": "populations",
    "intervention": "interventions",
    "comparator": "comparators",
    "outcome": "outcomes",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _run_id(timestamp: str) -> str:
    value = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    return "vocab-reconcile-" + value.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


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


def _field_data(claim: dict[str, Any], field_path: str) -> tuple[str, str | None, str]:
    if field_path in _FACETS:
        facet = claim.get(field_path) or {}
        return _FACETS[field_path], facet.get("code"), str(facet.get("label") or "")
    if field_path == "rwe.data_source_name":
        return (
            "data_sources",
            (claim.get("codes") or {}).get(field_path),
            str((claim.get("rwe") or {}).get("data_source_name") or ""),
        )
    return (
        "confounders",
        (claim.get("codes") or {}).get(field_path),
        field_path.split("/", 1)[-1],
    )


def _source_payload(claim: dict[str, Any]) -> dict[str, Any]:
    """Scientific/source content with normalization and workflow state removed."""
    value = deepcopy(claim)
    for key in ("proposal_refs", "codes", "code_status", "needs_review", "review_reasons"):
        value.pop(key, None)
    for field in _FACETS:
        facet = value.get(field)
        if isinstance(facet, dict):
            facet.pop("code", None)
    return value


def _semantic_review_reasons(claim: dict[str, Any]) -> list[str]:
    reasons = [
        reason for reason in (claim.get("review_reasons") or [])
        if "proposal requires semantic review" not in reason
    ]
    for field_path in sorted((claim.get("proposal_refs") or {})):
        if field_path in _FACETS:
            reasons.append(f"normalize: {field_path} proposal requires semantic review")
        elif field_path == "rwe.data_source_name":
            reasons.append("normalize: data_source proposal requires semantic review")
        else:
            label = field_path.split("/", 1)[-1]
            reasons.append(
                f"normalize: confounder proposal requires semantic review — {label!r}")
    return sorted(set(reasons))


def _all_codes_valid(claim: dict[str, Any], vocabs: dict[str, Vocab]) -> bool:
    for field, dimension in _FACETS.items():
        facet = claim.get(field)
        if not isinstance(facet, dict) or not str(facet.get("label") or "").strip():
            continue
        if facet.get("code") not in vocabs[dimension].entries:
            return False
    for field_path, code in (claim.get("codes") or {}).items():
        dimension = "data_sources" if field_path == "rwe.data_source_name" else "confounders"
        if code not in vocabs[dimension].entries:
            return False
    rwe = claim.get("rwe") or {}
    data_source = str(rwe.get("data_source_name") or "").strip()
    if data_source and (claim.get("codes") or {}).get(
            "rwe.data_source_name") not in vocabs["data_sources"].entries:
        return False
    for confounder in rwe.get("confounders") or []:
        label = str(confounder or "").strip()
        if not label or label.casefold() == "(unspecified)":
            continue
        field_path = f"rwe.confounders/{label}"
        if (claim.get("codes") or {}).get(field_path) not in vocabs["confounders"].entries:
            return False
    return not (claim.get("proposal_refs") or {})


def _refresh_completion(store: Path, vocab_root: Path, *, run_id: str,
                        receipt_path: Path) -> dict[str, Any]:
    previous = json.loads((store / "normalization-completion.json").read_text(encoding="utf-8"))
    source_relative = ((previous.get("lineage_recovery") or {}).get("source_field_ledger"))
    if source_relative:
        source_ledger = store / source_relative
    else:
        candidates = sorted(
            (store / "_audit" / "runs").glob("normalize-*/field-ledger.json"),
            key=lambda path: (path.stat().st_mtime_ns, path.as_posix()),
        )
        if not candidates:
            raise FileNotFoundError("normalization field ledger is unavailable")
        source_ledger = candidates[-1]
    field_records = [
        row for row in json.loads(source_ledger.read_text(encoding="utf-8"))
        if isinstance(row, dict) and row.get("disposition") != "proposal_integrity_failure"
    ]
    pool_paths = sorted(
        (store / "_audit" / "proposal-pools").glob("*.json"),
        key=lambda path: (path.stat().st_mtime_ns, path.name),
    )
    if not pool_paths:
        raise FileNotFoundError("proposal pool is unavailable")
    identity = vocabulary_identity(vocab_root)
    vocabs = {
        dimension: Vocab.load(dimension, root=vocab_root, read_only=True)
        for dimension in DIMENSIONS
    }
    pool = ProposalPool(
        pool_paths[-1], pool_id=pool_paths[-1].stem,
        base_vocabulary=identity, vocabs=vocabs,
    )
    from living_evidence.tools.pipeline.normalize_run import (
        _completion_report, _pending_active_proposal_ids,
    )
    pending_ids = _pending_active_proposal_ids(store, vocab_root, pool)
    completion = _completion_report(
        store, run_id, field_records,
        int((previous.get("technical_completion") or {}).get("persistence_failures") or 0),
        quarantined_proposal_ids=pending_ids,
    )
    if previous.get("lineage_recovery"):
        completion["lineage_recovery"] = previous["lineage_recovery"]
    completion["vocabulary_reconciliation"] = {
        "reconciliation_version": RECONCILIATION_VERSION,
        "source_field_ledger": source_ledger.relative_to(store).as_posix(),
        "pending_active_proposal_ids": len(pending_ids),
        "receipt_path": receipt_path.relative_to(store).as_posix(),
    }
    _atomic_json(store / "normalization-completion.json", completion)
    _atomic_json(receipt_path.parent / f"{run_id}-normalization-completion.json", completion)
    return {
        "pending_active_proposal_ids": len(pending_ids),
        "technical_completion_passed": completion["technical_completion"]["passed"],
        "synthesis_readiness_passed": completion["synthesis_readiness"]["passed"],
        "completion_gate_passed": completion["completion_gate"]["passed"],
        "completion_gate_reasons": completion["completion_gate"]["reasons"],
    }


def reconcile_existing_vocabulary(store_dir: str | Path, vocab_root: str | Path, *,
                                  apply: bool = False,
                                  timestamp: str | None = None) -> dict[str, Any]:
    store = Path(store_dir).expanduser().resolve(strict=False)
    vocab_root = Path(vocab_root).expanduser().resolve(strict=False)
    timestamp = timestamp or _now()
    run_id = _run_id(timestamp)
    records = load_proposal_records(store)
    vocabs = {
        dimension: Vocab.load(dimension, root=vocab_root, read_only=True)
        for dimension in DIMENSIONS
    }
    occurrences: dict[str, list[dict[str, Any]]] = defaultdict(list)
    claims: dict[Path, dict[str, Any]] = {}
    for path in active_claim_paths(store):
        claim = json.loads(path.read_text(encoding="utf-8"))
        claims[path] = claim
        for field_path, proposal_id in (claim.get("proposal_refs") or {}).items():
            dimension, code, label = _field_data(claim, field_path)
            occurrences[proposal_id].append({
                "claim_id": claim.get("claim_id"), "path": path,
                "field_path": field_path, "dimension": dimension,
                "code": code, "label": label,
            })

    decisions: dict[str, dict[str, Any]] = {}
    proposal_counts: Counter[str] = Counter()
    reference_counts: Counter[str] = Counter()
    for proposal_id, uses in occurrences.items():
        record = records.get(proposal_id) or {}
        dimension = str(record.get("dimension") or uses[0]["dimension"])
        labels = {
            str(label) for label in [
                *(record.get("source_labels") or []),
                (record.get("entry") or {}).get("label"),
                *((record.get("entry") or {}).get("synonyms") or []),
                *(use.get("label") for use in uses),
            ] if label
        }
        candidates = {
            str(use["code"]) for use in uses
            if use.get("code") in vocabs[dimension].entries
        }
        match_evidence = []
        for label in sorted(labels):
            matches = sorted({entry.code for entry in vocabs[dimension].alias_matches(label)})
            if matches:
                candidates.update(matches)
                match_evidence.append({"label": label, "codes": matches})
        if record.get("status") == "quarantined":
            category = "quarantined"
        elif len(candidates) == 1:
            category = "safe_match"
        elif len(candidates) > 1:
            category = "ambiguous"
        else:
            category = "unmatched"
        proposal_counts[category] += 1
        reference_counts[category] += len(uses)
        decisions[proposal_id] = {
            "proposal_id": proposal_id,
            "status": record.get("status"), "dimension": dimension,
            "category": category, "occurrence_count": len(uses),
            "target_code": next(iter(candidates)) if len(candidates) == 1 else None,
            "candidate_codes": sorted(candidates),
            "match_evidence": match_evidence,
        }

    pending_before = {
        proposal_id for proposal_id, uses in occurrences.items()
        if (records.get(proposal_id) or {}).get("status") in {
            "review_pending", "quarantined"}
        and any(use.get("code") not in vocabs[use["dimension"]].entries for use in uses)
    }

    changed: dict[Path, dict[str, Any]] = {}
    references_resolved = 0
    resolved_proposals: set[str] = set()
    before_sources = {path.name: _hash(_source_payload(claim)) for path, claim in claims.items()}
    for path, original in claims.items():
        claim = deepcopy(original)
        refs = dict(claim.get("proposal_refs") or {})
        codes = dict(claim.get("codes") or {})
        claim_changed = False
        for field_path, proposal_id in list(refs.items()):
            decision = decisions.get(proposal_id) or {}
            if decision.get("category") != "safe_match":
                continue
            target = decision["target_code"]
            if field_path in _FACETS:
                facet = dict(claim.get(field_path) or {})
                facet["code"] = target
                claim[field_path] = facet
            else:
                codes[field_path] = target
            refs.pop(field_path, None)
            references_resolved += 1
            resolved_proposals.add(proposal_id)
            claim_changed = True
        if not claim_changed:
            continue
        claim["codes"] = codes
        claim["proposal_refs"] = refs
        claim["code_status"] = "validated" if _all_codes_valid(claim, vocabs) else "provisional"
        reasons = _semantic_review_reasons(claim)
        claim["review_reasons"] = reasons
        claim["needs_review"] = bool(reasons)
        if _hash(_source_payload(claim)) != before_sources[path.name]:
            raise RuntimeError(f"scientific/source payload changed for {path.name}")
        changed[path] = claim

    pending_after = pending_before - resolved_proposals

    def semantically_blocked(claim: dict[str, Any], pending: set[str]) -> bool:
        relevance = (claim.get("relevance") or {}).get("disposition")
        return bool(
            relevance == "protocol_specific"
            and any(field in _FACETS and proposal_id in pending
                    for field, proposal_id in (claim.get("proposal_refs") or {}).items())
        )

    blocked_before = sum(
        semantically_blocked(claim, pending_before) for claim in claims.values())
    blocked_after = sum(
        semantically_blocked(changed.get(path, claim), pending_after)
        for path, claim in claims.items()
    )

    receipt_path = store / "_audit" / "vocabulary-reconciliation" / f"{run_id}.json"
    receipt: dict[str, Any] = {
        "schema_version": 1,
        "reconciliation_version": RECONCILIATION_VERSION,
        "run_id": run_id, "created_at": timestamp, "applied": bool(apply),
        "store": str(store), "vocabulary_identity": vocabulary_identity(vocab_root),
        "receipt_path": receipt_path.relative_to(store).as_posix(),
        "counts": {
            "active_proposal_ids": len(occurrences),
            "proposal_categories": dict(sorted(proposal_counts.items())),
            "reference_categories": dict(sorted(reference_counts.items())),
            "safe_proposals_resolved": len(resolved_proposals),
            "references_resolved": references_resolved,
            "claim_files_changed": len(changed),
            "pending_active_proposal_ids_before": len(pending_before),
            "pending_active_proposal_ids_projected_after": len(pending_after),
            "protocol_specific_claims_blocked_before": blocked_before,
            "protocol_specific_claims_projected_after": blocked_after,
        },
        "decisions": [decisions[key] for key in sorted(decisions)],
        "scientific_source_payload_unchanged": True,
    }
    if not apply:
        return receipt

    completion_path = store / "normalization-completion.json"
    completion_before = json.loads(completion_path.read_text(encoding="utf-8"))
    written: list[Path] = []
    try:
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
        receipt["completed_at"] = _now()
        _atomic_json(receipt_path, receipt)
    except BaseException:
        for path in written:
            _atomic_json(path, claims[path])
        _atomic_json(completion_path, completion_before)
        raise
    return receipt


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", required=True)
    parser.add_argument("--vocab-root", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    result = reconcile_existing_vocabulary(
        args.store, args.vocab_root, apply=args.apply)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
