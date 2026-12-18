"""EXT-002 claim hierarchy and contrast-compatibility rules.

The hierarchy separates navigation (outcome × population), scientific question
(estimand/contrast), and one atomic reported estimate.  IDs are deterministic,
but an absent attribute remains an explicit unknown and is never used as proof
that two records are scientifically compatible.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Claim, ClaimFamily, EstimandNode


HIERARCHY_SCHEMA_VERSION = 2
COMPATIBILITY_RULE_VERSION = "estimand-compatibility-v1"


def _norm(value: Any) -> Any:
    if isinstance(value, str):
        return " ".join(value.casefold().split())
    if isinstance(value, list):
        return [_norm(item) for item in value]
    if isinstance(value, dict):
        return {key: _norm(item) for key, item in sorted(value.items())
                if item not in (None, "", [], {}) and key not in {"quote", "confidence"}}
    return value


def _id(prefix: str, payload: Any) -> str:
    raw = json.dumps(_norm(payload), sort_keys=True, ensure_ascii=False,
                     separators=(",", ":"), default=str).encode("utf-8")
    return prefix + hashlib.sha256(raw).hexdigest()[:16]


def _facet_identity(facet) -> dict[str, Any] | None:
    if facet is None:
        return None
    # Codes are assigned later by Normalize and therefore cannot participate in
    # extraction identity. Quotes/confidence are provenance, not identity.
    return {"label": facet.label, "level": facet.level,
            "code_list": sorted(facet.code_list), "validation": facet.validation}


def hierarchy_identity(claim: Claim) -> dict[str, str]:
    family_payload = {
        "study_id": claim.study_id,
        "outcome": _facet_identity(claim.outcome),
        "population": _facet_identity(claim.population),
    }
    family_id = _id("cf_", family_payload)
    estimand_payload = {
        "family_id": family_id,
        "intervention": _facet_identity(claim.intervention),
        "comparator": _facet_identity(claim.comparator),
        "estimand": claim.estimand.model_dump() if claim.estimand else None,
        "time_frame": claim.estimate_attributes.time_frame,
        "outcome_measure": claim.estimate_attributes.outcome_measure,
        "analysis_population": claim.estimate_attributes.analysis_population,
        "population_summary_measure_fallback": (
            claim.finding.effect if claim.finding else None),
    }
    estimand_id = _id("es_", estimand_payload)
    # The analysis attributes are preferred. Finding is a conservative fallback
    # for legacy records whose analysis/time/arm identifiers were not extracted.
    estimate_payload = {
        "estimand_id": estimand_id,
        "analysis": claim.estimate_attributes.model_dump(),
        "finding_fallback": (claim.finding.model_dump(
            exclude={"quote", "source_disagreement"})
                             if claim.finding else None),
        "evidence_fallback": [span.model_dump(exclude={"quote"})
                              for span in claim.evidence],
    }
    estimate_id = _id("ce_", estimate_payload)
    return {"family": family_id, "estimand": estimand_id, "estimate": estimate_id}


def attach_hierarchy(claim: Claim, *, study_key: str | None = None) -> Claim:
    ids = hierarchy_identity(claim)
    review_seed = study_key or claim.study_id
    # Once issued, review identities remain stable across human corrections;
    # scientific hierarchy IDs may change to reflect the corrected content.
    review_keys = claim.review_keys or {
        "family": _id("rkf_", [review_seed, ids["family"]]),
        "estimand": _id("rke_", [review_seed, ids["estimand"]]),
        "estimate": _id("rkv_", [review_seed, ids["estimate"]]),
    }
    return claim.model_copy(update={
        "claim_family_id": ids["family"],
        "estimand_id": ids["estimand"],
        "estimate_id": ids["estimate"],
        "hierarchy_schema_version": HIERARCHY_SCHEMA_VERSION,
        "review_keys": review_keys,
    })


def build_hierarchy_nodes(claims: Iterable[Claim]) -> tuple[list[ClaimFamily], list[EstimandNode]]:
    claims = [attach_hierarchy(claim) for claim in claims]
    families: dict[str, list[Claim]] = defaultdict(list)
    estimands: dict[str, list[Claim]] = defaultdict(list)
    for claim in claims:
        families[claim.claim_family_id].append(claim)
        estimands[claim.estimand_id].append(claim)
    family_nodes = []
    from living_evidence.tools.claim_policy import synthesis_route

    def _summary(rows):
        summary: dict[str, int] = defaultdict(int)
        eligible = []
        for row in rows:
            route, reason = synthesis_route(row)
            summary[route or reason] += 1
            if route is not None:
                eligible.append(row.estimate_id)
        return dict(sorted(summary.items())), sorted(set(eligible))

    for family_id, rows in sorted(families.items()):
        first = rows[0]
        summary, eligible = _summary(rows)
        family_nodes.append(ClaimFamily(
            claim_family_id=family_id, study_id=first.study_id,
            outcome=first.outcome, population=first.population,
            estimand_ids=sorted({row.estimand_id for row in rows}),
            estimate_ids=sorted({row.estimate_id for row in rows}),
            disposition_summary=summary, eligible_estimate_ids=eligible,
            derivation={"method": "child_membership_rollup",
                        "evidence_copied_upward": False,
                        "source_claim_ids": sorted(row.claim_id for row in rows)},
        ))
    estimand_nodes = []
    for estimand_id, rows in sorted(estimands.items()):
        first = rows[0]
        summary, eligible = _summary(rows)
        estimand_nodes.append(EstimandNode(
            estimand_id=estimand_id, claim_family_id=first.claim_family_id,
            study_id=first.study_id, population=first.population,
            intervention=first.intervention, comparator=first.comparator,
            outcome=first.outcome, estimand=first.estimand,
            estimate_ids=sorted({row.estimate_id for row in rows}),
            disposition_summary=summary, eligible_estimate_ids=eligible,
            derivation={"method": "child_membership_rollup",
                        "evidence_copied_upward": False,
                        "source_claim_ids": sorted(row.claim_id for row in rows)},
        ))
    return family_nodes, estimand_nodes


def compatibility(left: Claim, right: Claim) -> dict[str, Any]:
    """Decide quantitative-pooling compatibility; unknown never equals unknown."""
    fields = {
        "population": (left.population.code or left.population.label,
                       right.population.code or right.population.label),
        "intervention": (left.intervention.code or left.intervention.label,
                         right.intervention.code or right.intervention.label),
        "comparator": ((left.comparator.code or left.comparator.label) if left.comparator else None,
                       (right.comparator.code or right.comparator.label) if right.comparator else None),
        "outcome": (left.outcome.code or left.outcome.label,
                    right.outcome.code or right.outcome.label),
        "time_frame": (left.estimate_attributes.time_frame
                       or (left.estimand.time_frame if left.estimand else None),
                       right.estimate_attributes.time_frame
                       or (right.estimand.time_frame if right.estimand else None)),
        "outcome_measure": (left.estimate_attributes.outcome_measure
                            or (left.estimand.outcome_measure if left.estimand else None),
                            right.estimate_attributes.outcome_measure
                            or (right.estimand.outcome_measure if right.estimand else None)),
        "analysis_population": (left.estimate_attributes.analysis_population
                                or (left.estimand.analysis_population if left.estimand else None),
                                right.estimate_attributes.analysis_population
                                or (right.estimand.analysis_population if right.estimand else None)),
        "effect_measure": (left.finding.effect if left.finding else None,
                           right.finding.effect if right.finding else None),
    }
    missing = sorted(name for name, pair in fields.items()
                     if pair[0] in (None, "") or pair[1] in (None, ""))
    mismatched = sorted(name for name, pair in fields.items()
                        if pair[0] not in (None, "") and pair[1] not in (None, "")
                        and _norm(pair[0]) != _norm(pair[1]))
    compatible = not missing and not mismatched
    return {"compatible": compatible,
            "disposition": ("compatible" if compatible else
                            "insufficient_information" if missing else "incompatible"),
            "missing": missing, "mismatched": mismatched,
            "rule_version": COMPATIBILITY_RULE_VERSION}


def pooling_signature(claim: Claim) -> str:
    """Conservative quantitative bucket; any missing required field stays unique."""
    values = {
        "estimand_id": claim.estimand_id,
        "time_frame": claim.estimate_attributes.time_frame
                      or (claim.estimand.time_frame if claim.estimand else None),
        "outcome_measure": claim.estimate_attributes.outcome_measure
                           or (claim.estimand.outcome_measure if claim.estimand else None),
        "analysis_population": claim.estimate_attributes.analysis_population
                               or (claim.estimand.analysis_population if claim.estimand else None),
        "effect_measure": claim.finding.effect if claim.finding else None,
        "causal_contrast": claim.estimand.causal_contrast if claim.estimand else None,
    }
    missing = sorted(key for key, value in values.items() if value in (None, ""))
    if missing:
        values["unknown_guard"] = claim.estimate_id or claim.claim_id
        values["missing"] = missing
    return _id("ps_", values)


def pooling_set_assessment(claims: Iterable[Claim]) -> dict[str, Any]:
    rows = list(claims)
    pairwise = []
    for index, left in enumerate(rows):
        for right in rows[index + 1:]:
            pairwise.append({"left": left.claim_id, "right": right.claim_id,
                             **compatibility(left, right)})
    shared: dict[str, list[str]] = defaultdict(list)
    for claim in rows:
        if claim.estimate_attributes.shared_control_id:
            shared[claim.estimate_attributes.shared_control_id].append(claim.claim_id)
    dependencies = {key: sorted(ids) for key, ids in shared.items() if len(ids) > 1}
    incompatible = [row for row in pairwise if not row["compatible"]]
    return {
        "compatible": not incompatible,
        "naive_independence_allowed": not dependencies,
        "dependency_aware_method_required": bool(dependencies),
        "shared_control_dependencies": dependencies,
        "pairwise": pairwise,
    }


def hierarchy_integrity(store: str | Path) -> dict[str, Any]:
    store = Path(store)
    claims = {node.claim_id: node for node in
              (read_node(path) for path in sorted((store / "claims").glob("c_*.json")))}
    families = {node.claim_family_id: node for node in
                (read_node(path) for path in sorted(
                    (store / "claim_families").glob("cf_*.json")))}
    estimands = {node.estimand_id: node for node in
                 (read_node(path) for path in sorted((store / "estimands").glob("es_*.json")))}
    failures = []
    estimates_seen = set()
    for claim in claims.values():
        if claim.claim_family_id not in families:
            failures.append({"kind": "orphan_claim_family", "claim_id": claim.claim_id})
        if claim.estimand_id not in estimands:
            failures.append({"kind": "orphan_claim_estimand", "claim_id": claim.claim_id})
        if claim.estimate_id in estimates_seen:
            failures.append({"kind": "duplicate_estimate_id", "estimate_id": claim.estimate_id})
        estimates_seen.add(claim.estimate_id)
    for family in families.values():
        for estimand_id in family.estimand_ids:
            node = estimands.get(estimand_id)
            if node is None or node.claim_family_id != family.claim_family_id:
                failures.append({"kind": "bad_family_estimand_link",
                                 "family_id": family.claim_family_id,
                                 "estimand_id": estimand_id})
        for estimate_id in family.estimate_ids:
            if estimate_id not in estimates_seen:
                failures.append({"kind": "bad_family_estimate_link",
                                 "family_id": family.claim_family_id,
                                 "estimate_id": estimate_id})
    for estimand in estimands.values():
        if estimand.claim_family_id not in families:
            failures.append({"kind": "orphan_estimand_family",
                             "estimand_id": estimand.estimand_id})
        for estimate_id in estimand.estimate_ids:
            if estimate_id not in estimates_seen:
                failures.append({"kind": "bad_estimand_estimate_link",
                                 "estimand_id": estimand.estimand_id,
                                 "estimate_id": estimate_id})
    return {"passed": not failures, "failures": failures,
            "claims": len(claims), "claim_families": len(families),
            "estimands": len(estimands), "estimates": len(estimates_seen)}


def view_projection(claims: Iterable[Claim], granularity: str) -> list[dict[str, Any]]:
    """Read-only view switch; it never changes scientific storage."""
    rows = [attach_hierarchy(claim) for claim in claims]
    if granularity == "contrast_specific":
        return [{"estimand_id": claim.estimand_id, "estimate_id": claim.estimate_id,
                 "claim_id": claim.claim_id} for claim in rows]
    if granularity != "outcome_population":
        raise ValueError("granularity must be contrast_specific or outcome_population")
    families, _ = build_hierarchy_nodes(rows)
    return [{"claim_family_id": node.claim_family_id,
             "estimand_ids": node.estimand_ids, "estimate_ids": node.estimate_ids,
             "child_count": len(node.estimate_ids), "result_bearing": False}
            for node in families]


def legacy_projection(family: ClaimFamily) -> dict[str, Any]:
    """Explicitly lossy adapter; never serializes a family as one old result."""
    return {"schema_version": "legacy-navigation-v1", "claim_id": None,
            "claim_family_id": family.claim_family_id,
            "outcome": family.outcome.model_dump(mode="json"),
            "population": family.population.model_dump(mode="json"),
            "child_count": len(family.estimate_ids),
            "child_estimate_ids": family.estimate_ids,
            "lossy": True, "finding": None,
            "limitation": "navigation-only family; read child Estimates for results"}


def materialize_hierarchy(source_store: str | Path, output_store: str | Path) -> dict[str, Any]:
    """Copy a store, enrich Claims, and materialize family/estimand nodes.

    Refuses an in-place target so migration is non-destructive. Re-running over
    the same source produces byte-equivalent scientific node content.
    """
    source, target = Path(source_store), Path(output_store)
    if source.resolve() == target.resolve():
        raise ValueError("hierarchy migration requires a separate output store")
    if target.exists():
        manifest_path = target / "_audit" / "claim-hierarchy-migration.json"
        if manifest_path.exists():
            prior = json.loads(manifest_path.read_text(encoding="utf-8"))
            if prior.get("source_store") == str(source.resolve()):
                return {**prior, "idempotent_reuse": True}
        raise FileExistsError(f"output store already exists and is not this migration: {target}")
    source_claim_hashes = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted((source / "claims").glob("c_*.json"))
    }
    shutil.copytree(source, target)
    claims = []
    unresolved = []
    for path in sorted((target / "claims").glob("c_*.json")):
        node = read_node(path)
        if not isinstance(node, Claim):
            continue
        node = attach_hierarchy(node)
        required = {
            "time_frame": node.estimate_attributes.time_frame
                          or (node.estimand.time_frame if node.estimand else None),
            "outcome_measure": node.estimate_attributes.outcome_measure
                               or (node.estimand.outcome_measure if node.estimand else None),
            "analysis_population": node.estimate_attributes.analysis_population
                                   or (node.estimand.analysis_population
                                       if node.estimand else None),
            "analysis_id": node.estimate_attributes.analysis_id,
            "arm_ids": node.estimate_attributes.arm_ids,
            "comparison_direction": node.estimate_attributes.comparison_direction,
        }
        missing = sorted(key for key, value in required.items() if value in (None, "", []))
        if missing:
            unresolved.append({"claim_id": node.claim_id, "unknown_attributes": missing,
                               "disposition": "review_required"})
        write_node(node, path)
        claims.append(node)
    family_nodes, estimand_nodes = build_hierarchy_nodes(claims)
    (target / "claim_families").mkdir(exist_ok=True)
    (target / "estimands").mkdir(exist_ok=True)
    for node in family_nodes:
        write_node(node, target / "claim_families" / f"{node.claim_family_id}.json")
    for node in estimand_nodes:
        write_node(node, target / "estimands" / f"{node.estimand_id}.json")
    manifest = {
        "schema_version": HIERARCHY_SCHEMA_VERSION,
        "source_store": str(source.resolve()), "output_store": str(target.resolve()),
        "claims": len(claims), "claim_families": len(family_nodes),
        "estimands": len(estimand_nodes), "destructive": False,
        "source_claim_hashes": source_claim_hashes,
        "unresolved_claims": len(unresolved),
        "rollback": {"action": "discard_output_and_use_source_store",
                     "source_store": str(source.resolve())},
    }
    manifest["idempotent_reuse"] = False
    audit = target / "_audit" / "claim-hierarchy-migration.json"
    audit.parent.mkdir(parents=True, exist_ok=True)
    audit.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    (audit.parent / "claim-hierarchy-unresolved.json").write_text(
        json.dumps(unresolved, indent=2) + "\n", encoding="utf-8")
    return manifest
