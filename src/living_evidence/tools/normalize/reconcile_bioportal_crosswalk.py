"""Resolve active proposal references through BioPortal-to-local crosswalks."""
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
    DIMENSIONS, load_proposal_records, proposal_integrity, vocabulary_identity,
)
from living_evidence.tools.normalize.reconcile_existing_vocab import (
    _all_codes_valid, _atomic_json, _field_data, _hash, _refresh_completion,
    _semantic_review_reasons, _source_payload,
)
from living_evidence.tools.normalize.vocab import Vocab


RECONCILIATION_VERSION = "bioportal-local-crosswalk-reconciliation-v1"
SAFE_TIERS = {
    "bioportal_exact_quick_review",
    "bioportal_canonical_quick_review",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _run_id(timestamp: str) -> str:
    value = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    return "bioportal-crosswalk-" + value.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _external_key(ontology: Any, identifier: Any) -> tuple[str, str] | None:
    name = str(ontology or "").upper().strip()
    code = str(identifier or "").strip()
    return (name, code) if name and code else None


def _local_crosswalk_index(vocabs: dict[str, Vocab]) -> dict[str, dict[tuple[str, str], set[str]]]:
    index: dict[str, dict[tuple[str, str], set[str]]] = {}
    for dimension, vocab in vocabs.items():
        rows: dict[tuple[str, str], set[str]] = defaultdict(set)
        for entry in vocab.entries.values():
            for ontology, identifier in entry.crosswalk.items():
                key = _external_key(ontology, identifier)
                if key is not None:
                    rows[key].add(entry.code)
        index[dimension] = rows
    return index


def _proposal_external_ids(evidence: dict[str, Any]) -> set[tuple[str, str]]:
    ids: set[tuple[str, str]] = set()
    for concept in evidence.get("canonical_matches") or []:
        if concept.get("obsolete") is True:
            continue
        key = _external_key(
            concept.get("ontology"), concept.get("code") or concept.get("notation"))
        if key is not None:
            ids.add(key)
    return ids


def reconcile_bioportal_crosswalk(
    store_dir: str | Path, vocab_root: str | Path, evidence_path: str | Path,
    *, apply: bool = False, timestamp: str | None = None,
) -> dict[str, Any]:
    store = Path(store_dir).expanduser().resolve(strict=False)
    vocab_root = Path(vocab_root).expanduser().resolve(strict=False)
    evidence_path = Path(evidence_path).expanduser().resolve(strict=False)
    timestamp = timestamp or _now()
    run_id = _run_id(timestamp)
    records = load_proposal_records(store)
    evidence_payload = json.loads(evidence_path.read_text(encoding="utf-8"))
    evidence_records = evidence_payload.get("records") or {}
    vocabs = {dimension: Vocab.load(dimension, root=vocab_root, read_only=True)
              for dimension in DIMENSIONS}
    crosswalk_index = _local_crosswalk_index(vocabs)

    claims: dict[Path, dict[str, Any]] = {}
    occurrences: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for path in active_claim_paths(store):
        claim = json.loads(path.read_text(encoding="utf-8"))
        claims[path] = claim
        for field_path, proposal_id in (claim.get("proposal_refs") or {}).items():
            dimension, code, label = _field_data(claim, field_path)
            occurrences[str(proposal_id)].append({
                "path": path, "field_path": field_path, "dimension": dimension,
                "code": code, "label": label,
            })

    decisions: dict[str, dict[str, Any]] = {}
    proposal_counts: Counter[str] = Counter()
    reference_counts: Counter[str] = Counter()
    for proposal_id, uses in occurrences.items():
        record = records.get(proposal_id) or {}
        evidence = evidence_records.get(proposal_id) or {}
        dimension = str(record.get("dimension") or uses[0]["dimension"])
        tier = str(evidence.get("review_tier") or "bioportal_evidence_unavailable")
        external_ids = _proposal_external_ids(evidence)
        candidates: set[str] = set()
        grounding: list[dict[str, Any]] = []
        for external_id in sorted(external_ids):
            codes = sorted(crosswalk_index.get(dimension, {}).get(external_id, set()))
            if codes:
                candidates.update(codes)
                grounding.append({"ontology": external_id[0], "identifier": external_id[1],
                                  "local_codes": codes})
        if record.get("status") == "quarantined":
            category = "quarantined"
        elif tier not in SAFE_TIERS:
            category = "expert_review"
        elif len(candidates) == 1:
            category = "safe_local_crosswalk"
        elif len(candidates) > 1:
            category = "ambiguous_local_crosswalk"
        else:
            category = "no_local_crosswalk"
        proposal_counts[category] += 1
        reference_counts[category] += len(uses)
        decisions[proposal_id] = {
            "proposal_id": proposal_id, "dimension": dimension,
            "proposal_status": record.get("status"), "review_tier": tier,
            "category": category, "occurrence_count": len(uses),
            "target_code": next(iter(candidates)) if len(candidates) == 1 else None,
            "candidate_codes": sorted(candidates),
            "external_ids": [{"ontology": key[0], "identifier": key[1]}
                             for key in sorted(external_ids)],
            "grounding": grounding,
        }

    changed: dict[Path, dict[str, Any]] = {}
    references_resolved = 0
    resolved_proposals: set[str] = set()
    before_sources = {path.name: _hash(_source_payload(claim))
                      for path, claim in claims.items()}
    for path, original in claims.items():
        claim = deepcopy(original)
        refs = dict(claim.get("proposal_refs") or {})
        codes = dict(claim.get("codes") or {})
        claim_changed = False
        for field_path, proposal_id in list(refs.items()):
            decision = decisions.get(str(proposal_id)) or {}
            if decision.get("category") != "safe_local_crosswalk":
                continue
            target = decision["target_code"]
            if field_path in {"population", "intervention", "comparator", "outcome"}:
                facet = dict(claim.get(field_path) or {})
                facet["code"] = target
                claim[field_path] = facet
            else:
                codes[field_path] = target
            refs.pop(field_path, None)
            references_resolved += 1
            resolved_proposals.add(str(proposal_id))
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

    receipt_path = store / "_audit" / "vocabulary-reconciliation" / f"{run_id}.json"
    receipt: dict[str, Any] = {
        "schema_version": 1, "reconciliation_version": RECONCILIATION_VERSION,
        "run_id": run_id, "created_at": timestamp, "applied": bool(apply),
        "store": str(store), "evidence_path": str(evidence_path),
        "vocabulary_identity": vocabulary_identity(vocab_root),
        "receipt_path": receipt_path.relative_to(store).as_posix(),
        "counts": {
            "active_proposal_ids": len(occurrences),
            "proposal_categories": dict(sorted(proposal_counts.items())),
            "reference_categories": dict(sorted(reference_counts.items())),
            "safe_proposals_resolved": len(resolved_proposals),
            "references_resolved": references_resolved,
            "claim_files_changed": len(changed),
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
        completion = json.loads(completion_path.read_text(encoding="utf-8"))
        try:
            evidence_audit_path = evidence_path.relative_to(store).as_posix()
        except ValueError:
            evidence_audit_path = str(evidence_path)
        completion["bioportal_crosswalk_reconciliation"] = {
            "reconciliation_version": RECONCILIATION_VERSION,
            "pending_active_proposal_ids": receipt["completion_gate_refresh"][
                "pending_active_proposal_ids"],
            "receipt_path": receipt_path.relative_to(store).as_posix(),
            "evidence_path": evidence_audit_path,
        }
        _atomic_json(completion_path, completion)
        _atomic_json(receipt_path.parent / f"{run_id}-normalization-completion.json", completion)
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
    parser.add_argument("--evidence", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    print(json.dumps(reconcile_bioportal_crosswalk(
        args.store, args.vocab_root, args.evidence, apply=args.apply),
        ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
