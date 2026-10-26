"""Typed semantic reconciliation for NOR-005/006/010.

The registry owns concepts; dimension value sets own occurrence roles.  Candidate
generation is deliberately separated from a final mapping decision, and active
vocabulary files are never changed by this module.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from living_evidence.tools.audit import utc_now
from living_evidence.tools.claims.curation import active_claim_paths
from living_evidence.tools.normalize.governance import DIMENSIONS, vocabulary_identity
from living_evidence.tools.normalize.vocab import Vocab, VocabEntry, normalize_alias


RelationType = Literal[
    "exact", "close", "broader", "narrower", "related", "composite",
    "wrong_role", "distinct", "insufficient_information",
]
DecisionStatus = Literal["deterministic", "human_reviewed", "review_pending", "rejected"]


def _hash(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str,
                     separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(value, indent=2, ensure_ascii=False, default=str) + "\n",
                   encoding="utf-8")
    tmp.replace(path)


class ConceptRecord(BaseModel):
    concept_id: str
    preferred_label: str
    definition: str | None = None
    synonyms: list[str] = Field(default_factory=list)
    external_ids: dict[str, str] = Field(default_factory=dict)
    external_mappings: list[dict[str, Any]] = Field(default_factory=list)
    status: Literal["validated", "provisional"] = "provisional"
    origins: list[dict[str, Any]] = Field(default_factory=list)


class DimensionBinding(BaseModel):
    binding_id: str
    concept_id: str
    dimension: str
    code: str
    context_qualifiers: dict[str, str] = Field(default_factory=dict)
    status: Literal["validated", "provisional"] = "provisional"


class SemanticRelation(BaseModel):
    relation_id: str
    source_concept_id: str
    target_concept_id: str | None = None
    relation: RelationType
    status: DecisionStatus = "review_pending"
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    source_vocabulary_version: str | None = None
    target_vocabulary_version: str | None = None
    candidate_method: str | None = None
    candidate_score: float | None = None
    policy_version: str = "semantic-reconciliation-v1"
    justification: str | None = None
    reviewer: str | None = None
    decided_at: str | None = None


class MappingOccurrence(BaseModel):
    occurrence_id: str
    source_label: str
    dimension: str
    field_path: str | None = None
    claim_id: str | None = None
    proposed_concept_id: str | None = None
    disposition: RelationType | Literal["unmapped"] = "unmapped"
    status: DecisionStatus = "review_pending"
    original_code: str | None = None
    source_vocabulary_version: str | None = None
    target_binding_id: str | None = None
    mapping_release_id: str | None = None
    evidence: list[dict[str, Any]] = Field(default_factory=list)


class Composition(BaseModel):
    composition_id: str
    original_label: str
    operator: Literal["AND", "OR", "PLUS", "REGIMEN", "SET", "UNKNOWN"]
    component_concept_ids: list[str] = Field(default_factory=list)
    qualifiers: dict[str, str] = Field(default_factory=dict)
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    status: DecisionStatus = "review_pending"


class SemanticRelease(BaseModel):
    schema_version: int = 1
    release_id: str
    parent_vocabulary: dict[str, Any]
    concepts: list[ConceptRecord]
    bindings: list[DimensionBinding]
    relations: list[SemanticRelation]
    occurrences: list[MappingOccurrence] = Field(default_factory=list)
    compositions: list[Composition] = Field(default_factory=list)
    publication_enabled: bool = False
    created_at: str


def _external_ids(entry: VocabEntry) -> dict[str, str]:
    return {str(key): str(value) for key, value in entry.crosswalk.items() if value}


DIMENSION_TEMPLATES = {
    "populations": ("age", "sex", "disease_state", "bmi_stratum"),
    "interventions": ("ingredient", "dose", "route", "frequency", "duration"),
    "comparators": ("concept", "dose", "route", "exposure_status"),
    "outcomes": ("endpoint", "measure", "time_frame", "threshold", "composite_operator"),
    "data_sources": ("asset", "region", "version", "coverage_period"),
    "confounders": ("concept", "measurement_window", "threshold"),
}


def separate_context_qualifiers(label: str, dimension: str) -> dict[str, Any]:
    """Recommendation-only decomposition using dimension-specific templates."""
    raw = " ".join(label.split())
    qualifiers: dict[str, str] = {}
    concept = raw
    if dimension == "outcomes":
        bmi = re.search(r"\s+(?:in|among)\s+(bmi\s*(?:>=|<=|>|<|≥|≤)?\s*\d+(?:\s*[-–]\s*\d+)?)\b",
                        concept, flags=re.I)
        if bmi:
            qualifiers["population_bmi_stratum"] = bmi.group(1)
            concept = concept[:bmi.start()].strip()
        time_match = re.search(r"\s+(?:at|by)\s+(\d+\s*(?:day|week|month|year)s?)\b",
                               concept, flags=re.I)
        if time_match:
            qualifiers["time_frame"] = time_match.group(1)
            concept = (concept[:time_match.start()] + concept[time_match.end():]).strip()
    if dimension in {"interventions", "comparators"}:
        dose = re.search(r"\b\d+(?:\.\d+)?\s*(?:mg|mcg|g)\b", concept, flags=re.I)
        if dose:
            qualifiers["dose"] = dose.group(0)
    return {"original_label": raw, "concept_label_candidate": concept,
            "qualifiers": qualifiers, "template": DIMENSION_TEMPLATES.get(dimension, ()),
            "status": "review_pending" if qualifiers else "not_decomposed",
            "information_discarded": False, "automatic_publication_allowed": False}


def _concept_id(entry: VocabEntry, dimension: str) -> str:
    if entry.concept_id:
        return entry.concept_id
    external = _external_ids(entry)
    if external and entry.status == "validated":
        return "cx_" + _hash({"external_ids": external})[:16]
    # Do not merge same wording across roles without reviewed equivalence.
    return "cx_" + _hash({"dimension": dimension, "code": entry.code,
                           "label": normalize_alias(entry.label)})[:16]


def _binding_id(concept_id: str, dimension: str, code: str) -> str:
    return "vb_" + _hash([concept_id, dimension, code])[:16]


def _relation_id(source: str, target: str | None, relation: str) -> str:
    return "sr_" + _hash([source, target, relation])[:16]


def import_registry(vocab_root: str | Path, dimensions=DIMENSIONS
                    ) -> tuple[list[ConceptRecord], list[DimensionBinding]]:
    concepts: dict[str, ConceptRecord] = {}
    bindings = []
    for dimension in dimensions:
        vocab = Vocab.load(dimension, root=Path(vocab_root), read_only=True)
        for entry in sorted(vocab.entries.values(), key=lambda item: item.code):
            concept_id = _concept_id(entry, dimension)
            origin = {"dimension": dimension, "code": entry.code}
            if concept_id not in concepts:
                concepts[concept_id] = ConceptRecord(
                    concept_id=concept_id, preferred_label=entry.label,
                    definition=entry.definition, synonyms=sorted(set(entry.synonyms)),
                    external_ids=_external_ids(entry),
                    external_mappings=[{
                        "system": system, "version": None, "code": code,
                        "direction": "entry_to_external", "relation": "exact_candidate",
                        "verified": entry.status == "validated",
                        "provenance": origin,
                    } for system, code in _external_ids(entry).items()],
                    status="validated" if entry.status == "validated" else "provisional",
                    origins=[origin])
            else:
                concept = concepts[concept_id]
                concept.origins.append(origin)
                concept.synonyms = sorted(set([*concept.synonyms, *entry.synonyms,
                                               entry.label]))
            bindings.append(DimensionBinding(
                binding_id=_binding_id(concept_id, dimension, entry.code),
                concept_id=concept_id, dimension=dimension, code=entry.code,
                context_qualifiers=entry.context_qualifiers,
                status="validated" if entry.status == "validated" else "provisional"))
    return sorted(concepts.values(), key=lambda item: item.concept_id), bindings


def compositional_assessment(entry: VocabEntry) -> dict[str, Any]:
    label = normalize_alias(entry.label)
    explicit = [str(item) for item in entry.composite]
    markers = [token for token in (" and ", " or ", " + ", "/") if token in label]
    return {
        "is_composite_candidate": bool(explicit or markers),
        "components": explicit,
        "lexical_markers": markers,
        "disposition": "composite" if explicit else
                       "insufficient_information" if markers else "distinct",
        "automatic_publication_allowed": False,
        "original_label": entry.label,
        "operator": ("AND" if " and " in label else "OR" if " or " in label
                     else "PLUS" if " + " in label else "UNKNOWN"),
        "round_trip_label": entry.label,
    }


def candidate_relations(concepts: list[ConceptRecord]) -> list[SemanticRelation]:
    """High-recall candidates only; lexical equality never auto-merges concepts."""
    by_alias: dict[str, set[str]] = defaultdict(set)
    by_external: dict[tuple[str, str], set[str]] = defaultdict(set)
    for concept in concepts:
        for label in [concept.preferred_label, *concept.synonyms]:
            if normalize_alias(label):
                by_alias[normalize_alias(label)].add(concept.concept_id)
        for system, code in concept.external_ids.items():
            by_external[(system, code)].add(concept.concept_id)
    candidates: dict[str, SemanticRelation] = {}
    for alias, ids in by_alias.items():
        ordered = sorted(ids)
        for index, source in enumerate(ordered):
            for target in ordered[index + 1:]:
                rid = _relation_id(source, target, "close")
                candidates[rid] = SemanticRelation(
                    relation_id=rid, source_concept_id=source,
                    target_concept_id=target, relation="close", status="review_pending",
                    candidate_method="normalized_alias",
                    evidence=[{"method": "normalized_alias", "value": alias,
                               "source_label": next(c.preferred_label for c in concepts
                                                    if c.concept_id == source),
                               "target_label": next(c.preferred_label for c in concepts
                                                    if c.concept_id == target)}])
    for (system, code), ids in by_external.items():
        ordered = sorted(ids)
        for index, source in enumerate(ordered):
            for target in ordered[index + 1:]:
                rid = _relation_id(source, target, "exact")
                candidates[rid] = SemanticRelation(
                    relation_id=rid, source_concept_id=source,
                    target_concept_id=target, relation="exact", status="deterministic",
                    candidate_method="same_verified_external_id",
                    evidence=[{"method": "same_verified_external_id",
                               "system": system, "code": code}])
    return sorted(candidates.values(), key=lambda item: item.relation_id)


def add_scored_candidates(release: SemanticRelease,
                          candidates: list[dict[str, Any]]) -> SemanticRelease:
    """Add ontology/lexical/embedding/LLM candidates without granting authority."""
    concepts = {item.concept_id for item in release.concepts}
    relations = {item.relation_id: item for item in release.relations}
    for row in candidates:
        method = row.get("method")
        if method not in {"ontology", "lexical", "embedding", "llm"}:
            raise ValueError(f"unsupported candidate method: {method}")
        source, target = row.get("source_concept_id"), row.get("target_concept_id")
        if source not in concepts or target not in concepts:
            raise ValueError("candidate references unknown concept")
        recommended = row.get("relation", "insufficient_information")
        if recommended not in {"exact", "close", "broader", "narrower", "related",
                               "composite", "wrong_role", "distinct",
                               "insufficient_information"}:
            raise ValueError(f"invalid candidate relation: {recommended}")
        rid = _relation_id(source, target, f"candidate:{method}:{recommended}")
        relations[rid] = SemanticRelation(
            relation_id=rid, source_concept_id=source, target_concept_id=target,
            relation=recommended, status="review_pending", candidate_method=method,
            candidate_score=row.get("score"),
            source_vocabulary_version=release.parent_vocabulary.get("version"),
            target_vocabulary_version=release.parent_vocabulary.get("version"),
            evidence=list(row.get("evidence") or []),
            justification="candidate only; requires typed review decision",
        )
    return release.model_copy(update={
        "relations": sorted(relations.values(), key=lambda item: item.relation_id),
        "publication_enabled": False,
    })


def build_semantic_release(vocab_root: str | Path, *,
                           proposal_delta: dict[str, Any] | None = None
                           ) -> SemanticRelease:
    concepts, bindings = import_registry(vocab_root)
    relations = candidate_relations(concepts)
    if proposal_delta:
        for row in proposal_delta.get("proposals", []):
            dimension = row.get("dimension")
            try:
                entry = VocabEntry.model_validate(row.get("entry") or {})
            except (TypeError, ValueError):
                continue
            concept_id = _concept_id(entry, dimension)
            if all(item.concept_id != concept_id for item in concepts):
                concepts.append(ConceptRecord(
                    concept_id=concept_id, preferred_label=entry.label,
                    definition=entry.definition, synonyms=entry.synonyms,
                    external_ids=_external_ids(entry), status="provisional",
                    origins=[{"dimension": dimension, "code": entry.code,
                              "proposal_id": row.get("proposal_id", "")}]))
            bindings.append(DimensionBinding(
                binding_id=_binding_id(concept_id, dimension, entry.code),
                concept_id=concept_id, dimension=dimension, code=entry.code,
                status="provisional"))
    parent = vocabulary_identity(vocab_root)
    relations = [relation.model_copy(update={
        "source_vocabulary_version": parent["version"],
        "target_vocabulary_version": parent["version"],
    }) for relation in relations]
    payload = {"parent": parent["fingerprint"],
               "concepts": [item.model_dump() for item in concepts],
               "bindings": [item.model_dump() for item in bindings],
               "relations": [item.model_dump() for item in relations]}
    return SemanticRelease(
        release_id="sem_" + _hash(payload)[:20], parent_vocabulary=parent,
        concepts=sorted(concepts, key=lambda item: item.concept_id),
        bindings=sorted(bindings, key=lambda item: item.binding_id), relations=relations,
        publication_enabled=False, created_at=utc_now())


def apply_relation_reviews(release: SemanticRelease,
                           decisions: dict[str, dict[str, Any]]) -> SemanticRelease:
    """Apply explicit relation decisions; no transitive closure is inferred."""
    known = {row.relation_id for row in release.relations}
    unknown = sorted(set(decisions) - known)
    if unknown:
        raise ValueError(f"unknown semantic relation ids: {unknown}")
    updated = []
    for relation in release.relations:
        decision = decisions.get(relation.relation_id)
        if not decision:
            updated.append(relation)
            continue
        kind = decision.get("relation")
        if kind not in {"exact", "close", "broader", "narrower", "related",
                        "composite", "wrong_role", "distinct",
                        "insufficient_information"}:
            raise ValueError(f"invalid relation decision: {kind}")
        updated.append(relation.model_copy(update={
            "relation": kind, "status": "human_reviewed",
            "reviewer": decision.get("reviewer") or "human",
            "decided_at": decision.get("decided_at") or utc_now(),
            "justification": decision.get("justification"),
            "evidence": [*relation.evidence, *(decision.get("evidence") or [])],
        }))
    return release.model_copy(update={"relations": updated,
                                      "publication_enabled": False})


def write_review_package(path: str | Path, release: SemanticRelease) -> dict[str, Any]:
    """Write a reversible, publication-disabled review artifact."""
    payload = release.model_dump(mode="json")
    payload["safety"] = {
        "active_vocabulary_mutated": False,
        "blind_transitive_closure": False,
        "lexical_candidates_are_final_decisions": False,
        "requires_human_review_for_non_external_exact": True,
    }
    _atomic_json(Path(path), payload)
    return payload


def inventory_report(vocab_root: str | Path,
                     baseline_root: str | Path | None = None) -> dict[str, Any]:
    """Inventory every entry, including legacy provisional records."""
    rows = []
    baseline = {}
    if baseline_root is not None:
        for dimension in DIMENSIONS:
            baseline[dimension] = set(Vocab.load(
                dimension, root=Path(baseline_root), read_only=True).entries)
    by_dimension = {}
    for dimension in DIMENSIONS:
        vocab = Vocab.load(dimension, root=Path(vocab_root), read_only=True)
        counts = {"total": 0, "validated": 0, "provisional": 0,
                  "run_addition": 0, "legacy_provisional": 0}
        for entry in vocab.entries.values():
            counts["total"] += 1
            status = "validated" if entry.status == "validated" else "provisional"
            counts[status] += 1
            added = bool(baseline_root is not None
                         and entry.code not in baseline.get(dimension, set()))
            origin = "run_addition" if added else "legacy_baseline"
            if status == "provisional":
                counts["run_addition" if added else "legacy_provisional"] += 1
            rows.append({
                "dimension": dimension, "code": entry.code, "status": status,
                "origin": origin,
                "legacy_provenance_unknown": status == "provisional" and not added,
            })
        by_dimension[dimension] = counts
    totals = {key: sum(row[key] for row in by_dimension.values())
              for key in ("total", "validated", "provisional", "run_addition",
                          "legacy_provisional")}
    return {"by_dimension": by_dimension, "totals": totals, "entries": rows,
            "complete_inventory": totals["total"] == len(rows)}


def project_dimensions(release: SemanticRelease) -> dict[str, bytes]:
    """Deterministic compatibility projections; the registry stays authoritative."""
    concepts = {item.concept_id: item for item in release.concepts}
    projected: dict[str, list[dict[str, Any]]] = {dimension: [] for dimension in DIMENSIONS}
    for binding in sorted(release.bindings, key=lambda item: (item.dimension, item.code)):
        concept = concepts.get(binding.concept_id)
        if concept is None:
            continue
        projected[binding.dimension].append({
            "code": binding.code, "concept_id": concept.concept_id,
            "label": concept.preferred_label, "definition": concept.definition,
            "synonyms": sorted(concept.synonyms), "crosswalk": concept.external_ids,
            "status": binding.status, "allowed_roles": [binding.dimension],
            "context_qualifiers": binding.context_qualifiers,
            "composite": [], "broader": [], "narrower": [],
        })
    return {dimension: (json.dumps(rows, indent=2, ensure_ascii=False,
                                   sort_keys=True) + "\n").encode("utf-8")
            for dimension, rows in projected.items()}


def graph_integrity(release: SemanticRelease) -> dict[str, Any]:
    concepts = {item.concept_id for item in release.concepts}
    bindings = {item.binding_id for item in release.bindings}
    failures = []
    seen_codes = set()
    for binding in release.bindings:
        if binding.concept_id not in concepts:
            failures.append({"kind": "dangling_binding", "id": binding.binding_id})
        if binding.dimension not in DIMENSIONS:
            failures.append({"kind": "invalid_dimension", "id": binding.binding_id})
        key = (binding.dimension, binding.code)
        if key in seen_codes:
            failures.append({"kind": "duplicate_dimension_code", "key": key})
        seen_codes.add(key)
    pair_relations: dict[tuple[str, str], set[str]] = defaultdict(set)
    broader_edges = set()
    for relation in release.relations:
        if relation.source_concept_id not in concepts or (
                relation.target_concept_id and relation.target_concept_id not in concepts):
            failures.append({"kind": "dangling_relation", "id": relation.relation_id})
            continue
        if relation.target_concept_id:
            pair = tuple(sorted([relation.source_concept_id, relation.target_concept_id]))
            pair_relations[pair].add(relation.relation)
            if relation.relation == "broader":
                broader_edges.add((relation.source_concept_id, relation.target_concept_id))
    for pair, kinds in pair_relations.items():
        if "exact" in kinds and kinds & {"distinct", "broader", "narrower", "wrong_role"}:
            failures.append({"kind": "contradictory_relations", "pair": pair,
                             "relations": sorted(kinds)})
    for source, target in broader_edges:
        if (target, source) in broader_edges:
            failures.append({"kind": "broader_cycle", "pair": [source, target]})
    for occurrence in release.occurrences:
        if occurrence.target_binding_id and occurrence.target_binding_id not in bindings:
            failures.append({"kind": "dangling_occurrence_binding",
                             "id": occurrence.occurrence_id})
    for composition in release.compositions:
        for component in composition.component_concept_ids:
            if component not in concepts:
                failures.append({"kind": "dangling_composition_component",
                                 "id": composition.composition_id,
                                 "component": component})
    return {"passed": not failures, "failures": failures,
            "concepts": len(concepts), "bindings": len(bindings),
            "relations": len(release.relations),
            "publication_enabled": release.publication_enabled}


def occurrence_migration_dry_run(store: str | Path,
                                 release: SemanticRelease) -> dict[str, Any]:
    """Resolve existing codes without rewriting Claims or choosing first targets."""
    store = Path(store)
    by_code: dict[tuple[str, str], list[DimensionBinding]] = defaultdict(list)
    for binding in release.bindings:
        by_code[(binding.dimension, binding.code)].append(binding)
    facet_dims = {"population": "populations", "intervention": "interventions",
                  "comparator": "comparators", "outcome": "outcomes"}
    occurrences = []
    before = {}
    for path in active_claim_paths(store):
        raw = json.loads(path.read_text(encoding="utf-8"))
        before[path.name] = _hash(raw)
        for field, dimension in facet_dims.items():
            code = (raw.get(field) or {}).get("code")
            if not code:
                continue
            matches = by_code.get((dimension, code), [])
            disposition = "exact" if len(matches) == 1 else (
                "insufficient_information" if matches else "unmapped")
            occurrences.append(MappingOccurrence(
                occurrence_id="mo_" + _hash([raw.get("claim_id"), field, code])[:16],
                source_label=(raw.get(field) or {}).get("label", ""),
                dimension=dimension, field_path=field,
                claim_id=raw.get("claim_id"), original_code=code,
                source_vocabulary_version=release.parent_vocabulary.get("version"),
                proposed_concept_id=(matches[0].concept_id if len(matches) == 1 else None),
                target_binding_id=(matches[0].binding_id if len(matches) == 1 else None),
                mapping_release_id=release.release_id, disposition=disposition,
                status="deterministic" if len(matches) == 1 else "review_pending",
                evidence=[{"method": "existing_dimension_code", "code": code}],
            ).model_dump(mode="json"))
    after = {path.name: _hash(json.loads(path.read_text(encoding="utf-8")))
             for path in active_claim_paths(store)}
    return {
        "release_id": release.release_id, "mode": "dry_run",
        "claims_mutated": before != after, "occurrences": occurrences,
        "resolved": sum(row["status"] == "deterministic" for row in occurrences),
        "review_required": sum(row["status"] == "review_pending" for row in occurrences),
        "before_claim_hashes": before, "after_claim_hashes": after,
        "active_vocabulary_mutated": False,
        "impact_report": {
            "concept_changes": 0, "claim_code_changes": 0,
            "canonical_group_changes": 0, "merges": 0, "splits": 0,
            "unresolved_occurrences": sum(
                row["status"] == "review_pending" for row in occurrences),
            "count_reconciled": len(occurrences) == (
                sum(row["status"] == "deterministic" for row in occurrences)
                + sum(row["status"] == "review_pending" for row in occurrences)),
            "synthesis_run_implicitly": False,
        },
    }


def assess_occurrence_role(label: str, dimension: str, *, field_path: str,
                           context: str | None = None) -> dict[str, Any]:
    """Conservative context-aware role recommendation; never deletes a Claim."""
    text = normalize_alias(" ".join([label, context or ""]))
    citation_like = bool(__import__("re").search(r"\b(et al|reference|study)\b|\(\d+\)", text))
    threshold_like = any(token in text for token in (">", "<", "≥", "≤", "threshold"))
    if dimension == "data_sources" and citation_like:
        disposition, reason = "wrong_role", "citation provenance is not a data asset"
    elif dimension == "interventions" and threshold_like:
        disposition, reason = "wrong_role", "threshold contrast requires exposure/stratum review"
    else:
        disposition, reason = "insufficient_information", "role needs occurrence evidence review"
    return {"label": label, "dimension": dimension, "field_path": field_path,
            "disposition": disposition, "reason": reason,
            "recommendation_only": True, "claim_deleted": False}


def make_reference_sample(release: SemanticRelease, *, per_dimension: int = 25
                          ) -> dict[str, Any]:
    """Deterministic stratified packet for blinded dual-human review."""
    concepts = {item.concept_id: item for item in release.concepts}
    rows = []
    for dimension in DIMENSIONS:
        candidates = [binding for binding in release.bindings
                      if binding.dimension == dimension and binding.status == "provisional"]
        candidates.sort(key=lambda item: _hash([release.release_id, item.binding_id]))
        for binding in candidates[:per_dimension]:
            concept = concepts[binding.concept_id]
            rows.append({
                "item_id": "ref_" + _hash(binding.binding_id)[:16],
                "dimension": dimension, "binding_id": binding.binding_id,
                "label": concept.preferred_label, "definition": concept.definition,
                "external_mappings": concept.external_mappings,
                "reviewer_a": None, "reviewer_b": None, "adjudication": None,
                "model_recommendation_hidden": True,
            })
    return {"schema_version": 1, "release_id": release.release_id,
            "sampling": "deterministic_stratified_by_dimension",
            "per_dimension": per_dimension, "items": rows,
            "reference_complete": False}


def calibration_report(reference: dict[str, Any], predictions: dict[str, dict[str, Any]]
                       ) -> dict[str, Any]:
    """Relation/action-specific descriptive metrics; never enables publication."""
    by_dimension: dict[str, dict[str, int]] = defaultdict(
        lambda: {"n": 0, "correct": 0, "abstained": 0, "severe_errors": 0})
    by_relation: dict[str, dict[str, int]] = defaultdict(
        lambda: {"n": 0, "correct": 0})
    evaluated = 0
    for item in reference.get("items", []):
        truth = item.get("adjudication")
        if not truth:
            continue
        evaluated += 1
        dimension = item["dimension"]
        pred = predictions.get(item["item_id"], {})
        predicted = pred.get("relation")
        row = by_dimension[dimension]
        row["n"] += 1
        if predicted in (None, "insufficient_information"):
            row["abstained"] += 1
        elif predicted == truth.get("relation"):
            row["correct"] += 1
        elif pred.get("severity") == "severe":
            row["severe_errors"] += 1
        relation = truth.get("relation", "unknown")
        by_relation[relation]["n"] += 1
        by_relation[relation]["correct"] += int(predicted == relation)
    return {
        "evaluated": evaluated, "by_dimension": dict(by_dimension),
        "by_relation": dict(by_relation),
        "publication_enabled": False,
        "automation_accepted": False,
        "reason": ("dual-human reference incomplete" if evaluated == 0 else
                   "action-specific precision criteria require separate approval"),
        "global_threshold_declared_safe": False,
    }
