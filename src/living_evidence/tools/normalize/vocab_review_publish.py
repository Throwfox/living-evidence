"""Build a conservative, version-bound publication package from vocab triage.

The triage workbook is a review aid.  This module performs the stricter checks
required before an ``auto_resolved`` row can enter the shared vocabulary:

* the proposal must exist in the frozen source delta;
* each ontology may contribute at most one current identifier;
* same-dimension concepts sharing the same external identifiers are merged;
* deterministic aliases must be unique within their dimension; and
* every publication decision retains its proposal and BioPortal provenance.

The returned package is accepted by :func:`apply_proposal_review`.  Publication
therefore still uses the repository's atomic, versioned vocabulary release
mechanism.
"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from living_evidence.tools.normalize.governance import DIMENSIONS, vocabulary_identity
from living_evidence.tools.normalize.vocab import Vocab, VocabEntry, normalize_alias


PUBLISHABLE_TIERS = {
    "bioportal_exact_quick_review",
    "bioportal_canonical_quick_review",
}


def _hash(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False,
                     separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _load(path: str | Path) -> dict[str, Any]:
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"expected a JSON object: {path}")
    return value


def _external_ids(row: dict[str, Any]) -> tuple[dict[str, str], str | None]:
    """Return one current identifier per ontology or a conservative deferral."""
    by_ontology: dict[str, set[str]] = defaultdict(set)
    for concept in ((row.get("bioportal") or {}).get("canonical_matches") or []):
        if concept.get("obsolete") is True:
            continue
        ontology = str(concept.get("ontology") or "").upper().strip()
        code = str(concept.get("code") or concept.get("notation") or "").strip()
        if ontology and code:
            by_ontology[ontology].add(code)
    ambiguous = sorted(name for name, codes in by_ontology.items() if len(codes) > 1)
    if ambiguous:
        return {}, "multiple current identifiers in " + ", ".join(ambiguous)
    crosswalk = {name: next(iter(codes)) for name, codes in sorted(by_ontology.items())
                 if codes}
    if not crosswalk:
        return {}, "no unambiguous current external identifier"
    return crosswalk, None


def _aliases(entry: dict[str, Any], row: dict[str, Any]) -> set[str]:
    values = {
        str(entry.get("label") or "").strip(),
        str(row.get("proposed_term") or "").strip(),
        *(str(value).strip() for value in (row.get("source_labels") or [])),
    }
    return {value for value in values if value}


def build_grounded_publication_package(
    triage_path: str | Path,
    proposal_delta_path: str | Path,
    *,
    vocab_root: str | Path,
) -> dict[str, Any]:
    """Create reviewed publication decisions plus a complete audit receipt."""
    triage = _load(triage_path)
    source_delta = _load(proposal_delta_path)
    root = Path(vocab_root)
    current = vocabulary_identity(root)
    base = source_delta.get("base_vocabulary") or {}
    if base.get("fingerprint") != current["fingerprint"]:
        raise ValueError("source proposal delta does not match the active vocabulary")

    proposals = {
        str(row.get("proposal_id")): row
        for row in (source_delta.get("proposals") or [])
        if isinstance(row, dict) and row.get("proposal_id")
    }
    triage_rows = [row for row in (triage.get("records") or [])
                   if isinstance(row, dict) and row.get("category") == "auto_resolved"]

    deferred: list[dict[str, Any]] = []
    reused: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    for row in triage_rows:
        proposal_id = str(row.get("proposal_id") or "")
        if row.get("bioportal_review_tier") == "local_exact_reuse":
            reused.append({
                "proposal_id": proposal_id, "dimension": row.get("dimension"),
                "code": row.get("proposed_code"), "reason": "existing local exact reuse",
            })
            continue
        proposal = proposals.get(proposal_id)
        if proposal is None:
            deferred.append({"proposal_id": proposal_id,
                             "reason": "proposal absent from frozen source delta"})
            continue
        if row.get("bioportal_review_tier") not in PUBLISHABLE_TIERS:
            deferred.append({"proposal_id": proposal_id,
                             "reason": "review tier is not eligible for grounded publication"})
            continue
        if row.get("conflict_count") or row.get("composite_parts"):
            deferred.append({"proposal_id": proposal_id,
                             "reason": "proposal retains a conflict or composite structure"})
            continue
        crosswalk, reason = _external_ids(row)
        if reason:
            deferred.append({"proposal_id": proposal_id, "reason": reason})
            continue
        raw_entry = dict(proposal.get("entry") or {})
        entry = VocabEntry.model_validate({**raw_entry, "crosswalk": crosswalk})
        candidates.append({
            "proposal_id": proposal_id,
            "row": row,
            "proposal": proposal,
            "entry": entry,
            "aliases": _aliases(raw_entry, row),
            "crosswalk": crosswalk,
        })

    # Merge same-dimension proposals grounded to the same complete external-id
    # set.  A slash-delimited preferred label is retained for expert review
    # because it can encode a naming transition or composite concept.
    by_grounding: dict[tuple[str, tuple[tuple[str, str], ...]], list[dict[str, Any]]] = defaultdict(list)
    for candidate in candidates:
        key = (str(candidate["proposal"].get("dimension") or ""),
               tuple(sorted(candidate["crosswalk"].items())))
        by_grounding[key].append(candidate)
    merged_ids: set[str] = set()
    retained: list[dict[str, Any]] = []
    for members in by_grounding.values():
        if len(members) == 1:
            retained.append(members[0])
            continue
        if any("/" in member["entry"].label for member in members):
            for member in members:
                deferred.append({
                    "proposal_id": member["proposal_id"],
                    "reason": "same grounded concept has competing slash-delimited labels",
                })
            continue
        ordered = sorted(
            members,
            key=lambda item: (-int(item["row"].get("frequency") or 0),
                              item["proposal_id"]),
        )
        leader = ordered[0]
        for member in ordered[1:]:
            leader["aliases"].update(member["aliases"])
            merged_ids.add(member["proposal_id"])
            reused.append({
                "proposal_id": member["proposal_id"],
                "dimension": member["proposal"].get("dimension"),
                "code": leader["entry"].code,
                "reason": f"same grounded concept merged into {leader['proposal_id']}",
            })
        retained.append(leader)

    existing_aliases: dict[str, dict[str, set[str]]] = {}
    existing_entries: dict[str, dict[str, VocabEntry]] = {}
    for dimension in DIMENSIONS:
        vocab = Vocab.load(dimension, root=root, read_only=True)
        existing_entries[dimension] = dict(vocab.entries)
        existing_aliases[dimension] = {
            code: {normalize_alias(entry.label),
                   *(normalize_alias(value) for value in entry.synonyms)}
            for code, entry in vocab.entries.items()
        }
    preferred: dict[tuple[str, str], list[str]] = defaultdict(list)
    alias_owners: dict[tuple[str, str], set[str]] = defaultdict(set)
    for candidate in retained:
        dimension = str(candidate["proposal"].get("dimension") or "")
        proposal_id = candidate["proposal_id"]
        preferred[(dimension, normalize_alias(candidate["entry"].label))].append(proposal_id)
        for value in candidate["aliases"]:
            alias_owners[(dimension, normalize_alias(value))].add(proposal_id)

    publishable: list[dict[str, Any]] = []
    for candidate in retained:
        proposal_id = candidate["proposal_id"]
        dimension = str(candidate["proposal"].get("dimension") or "")
        entry: VocabEntry = candidate["entry"]
        label_key = normalize_alias(entry.label)
        if len(preferred[(dimension, label_key)]) > 1:
            deferred.append({"proposal_id": proposal_id,
                             "reason": "preferred label collides within the publication batch"})
            continue
        collisions = [code for code, aliases in existing_aliases[dimension].items()
                      if label_key in aliases and code != entry.code]
        if collisions:
            deferred.append({
                "proposal_id": proposal_id,
                "reason": "preferred label collides with existing code " + collisions[0],
            })
            continue

        safe_aliases: list[str] = []
        dropped_aliases: list[str] = []
        for value in sorted(candidate["aliases"], key=normalize_alias):
            key = normalize_alias(value)
            if not key or key == label_key:
                continue
            existing_collision = any(
                key in aliases and code != entry.code
                for code, aliases in existing_aliases[dimension].items())
            if existing_collision or len(alias_owners[(dimension, key)]) > 1:
                dropped_aliases.append(value)
            else:
                safe_aliases.append(value)

        candidate_external = set(candidate["crosswalk"].items())
        cross_dimension_conflicts = []
        filtered_aliases: list[str] = []
        for value in safe_aliases:
            alias_key = normalize_alias(value)
            unsafe_alias = False
            for other_dimension, other_entries in existing_entries.items():
                if other_dimension == dimension:
                    continue
                for other in other_entries.values():
                    other_aliases = {normalize_alias(other.label),
                                     *(normalize_alias(item) for item in other.synonyms)}
                    if alias_key not in other_aliases:
                        continue
                    other_external = {(str(name).upper(), str(identifier))
                                      for name, identifier in other.crosswalk.items()
                                      if identifier}
                    if candidate_external & other_external:
                        cross_dimension_conflicts.append({
                            "dimension": other_dimension, "code": other.code,
                            "basis": "shared_external_identifier",
                        })
                    else:
                        unsafe_alias = True
            if unsafe_alias:
                dropped_aliases.append(value)
            else:
                filtered_aliases.append(value)
        safe_aliases = filtered_aliases

        for other_dimension, other_entries in existing_entries.items():
            if other_dimension == dimension:
                continue
            for other in other_entries.values():
                other_aliases = {normalize_alias(other.label),
                                 *(normalize_alias(item) for item in other.synonyms)}
                code_collision = other.code == entry.code
                label_collision = label_key in other_aliases
                if not code_collision and not label_collision:
                    continue
                other_external = {(str(name).upper(), str(identifier))
                                  for name, identifier in other.crosswalk.items()
                                  if identifier}
                external_overlap = candidate_external & other_external
                if external_overlap or label_collision:
                    cross_dimension_conflicts.append({
                        "dimension": other_dimension, "code": other.code,
                        "basis": ("shared_external_identifier" if external_overlap
                                  else "same_role_specific_alias"),
                    })
                elif code_collision:
                    cross_dimension_conflicts.append({
                        "dimension": other_dimension, "code": other.code,
                        "basis": "dimension_scoped_code",
                    })

        # Include other candidates because the atomic release applies decisions
        # sequentially and validates cross-dimension collisions against entries
        # already staged in this same batch.
        for other_candidate in retained:
            if other_candidate["proposal_id"] == proposal_id:
                continue
            other_dimension = str(other_candidate["proposal"].get("dimension") or "")
            if other_dimension == dimension:
                continue
            other_entry: VocabEntry = other_candidate["entry"]
            other_external = set(other_candidate["crosswalk"].items())
            code_collision = other_entry.code == entry.code
            other_aliases = {normalize_alias(other_entry.label),
                             *(normalize_alias(item) for item in other_candidate["aliases"])}
            wanted_aliases = {label_key, *(normalize_alias(item) for item in safe_aliases)}
            label_collision = bool(wanted_aliases & other_aliases)
            if code_collision or label_collision:
                external_overlap = candidate_external & other_external
                if external_overlap or label_collision:
                    cross_dimension_conflicts.append({
                        "dimension": other_dimension, "code": other_entry.code,
                        "basis": ("shared_external_identifier" if external_overlap
                                  else "same_role_specific_alias"),
                    })
                elif code_collision:
                    cross_dimension_conflicts.append({
                        "dimension": other_dimension, "code": other_entry.code,
                        "basis": "dimension_scoped_code",
                    })
        entry = entry.model_copy(update={
            "synonyms": safe_aliases,
            "crosswalk": candidate["crosswalk"],
            "status": "validated",
        })
        publishable.append({
            **candidate,
            "entry": entry,
            "dropped_aliases": dropped_aliases,
            "allow_cross_dimension_collision": bool(cross_dimension_conflicts),
            "cross_dimension_grounding": cross_dimension_conflicts,
        })

    selected_proposals = []
    decisions: dict[str, dict[str, Any]] = {}
    audit_rows = []
    for candidate in sorted(publishable, key=lambda item: (
            item["proposal"].get("dimension"), item["entry"].code,
            item["proposal_id"])):
        proposal = dict(candidate["proposal"])
        proposal["entry"] = candidate["entry"].model_dump(mode="json")
        selected_proposals.append(proposal)
        decisions[candidate["proposal_id"]] = {
            "action": "publish",
            "entry": candidate["entry"].model_dump(mode="json"),
            "allow_cross_dimension_collision": candidate["allow_cross_dimension_collision"],
        }
        audit_rows.append({
            "proposal_id": candidate["proposal_id"],
            "dimension": proposal.get("dimension"),
            "code": candidate["entry"].code,
            "label": candidate["entry"].label,
            "frequency": candidate["row"].get("frequency"),
            "review_tier": candidate["row"].get("bioportal_review_tier"),
            "crosswalk": candidate["crosswalk"],
            "published_aliases": candidate["entry"].synonyms,
            "dropped_ambiguous_aliases": candidate["dropped_aliases"],
            "cross_dimension_grounding": candidate["cross_dimension_grounding"],
            "source": {
                "triage_schema": triage.get("schema_version"),
                "source_delta_id": source_delta.get("delta_id"),
            },
        })

    delta_seed = {
        "source_delta_id": source_delta.get("delta_id"),
        "base": current["fingerprint"],
        "proposals": selected_proposals,
    }
    delta = {
        "schema_version": 1,
        "delta_id": "vd_grounded_" + _hash(delta_seed)[:20],
        "created_at": source_delta.get("created_at"),
        "pool_id": source_delta.get("pool_id"),
        "pool_path": None,
        "source_pool_path": source_delta.get("pool_path"),
        "base_vocabulary": current,
        "source_delta_id": source_delta.get("delta_id"),
        "proposals": selected_proposals,
    }
    deferred.sort(key=lambda row: row["proposal_id"])
    reused.sort(key=lambda row: row["proposal_id"])
    return {
        "schema_version": "grounded-vocabulary-publication-v1",
        "delta": delta,
        "decisions": decisions,
        "audit": {
            "triage_path": str(triage_path),
            "proposal_delta_path": str(proposal_delta_path),
            "active_vocabulary_before": current,
            "auto_resolved_reviewed": len(triage_rows),
            "published": len(selected_proposals),
            "reused_or_merged": len(reused),
            "deferred": len(deferred),
            "merged_proposal_ids": sorted(merged_ids),
            "published_records": audit_rows,
            "reused_records": reused,
            "deferred_records": deferred,
        },
    }


def write_grounded_publication_package(
    triage_path: str | Path,
    proposal_delta_path: str | Path,
    output_path: str | Path,
    *,
    vocab_root: str | Path,
) -> dict[str, Any]:
    package = build_grounded_publication_package(
        triage_path, proposal_delta_path, vocab_root=vocab_root)
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(package, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")
    return package
