"""Deterministic triage for normalization vocabulary proposals.

The triage keeps every proposal-pool record and routes it to one operational
queue.  It does not publish or mutate the frozen vocabulary.
"""
from __future__ import annotations

import argparse
import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


AUTO_GROUNDED_TIERS = {
    "local_exact_reuse",
    "bioportal_exact_quick_review",
    "bioportal_canonical_quick_review",
}

_CONNECTOR_RE = re.compile(
    r"\b(and|or|versus|vs\.?|with\s+and\s+without)\b", re.IGNORECASE
)
_POPULATION_HEAD_RE = re.compile(
    r"\b(adults?|patients?|individuals?|people|persons?|women|men|children|"
    r"adolescents?|participants?|beneficiaries|members?|users?)\b",
    re.IGNORECASE,
)
_POPULATION_QUALIFIER_RE = re.compile(
    r"\b(with|without|who|receiving|using|treated|initiating|starting|having|"
    r"diagnosed|eligible|aged|age|history|prior|new[- ]user)\b",
    re.IGNORECASE,
)
_OUTCOME_MEASURE_RE = re.compile(
    r"\b(incidence|risk|rate|rates|mortality|survival|recurrence|prevalence|"
    r"hospitali[sz]ation|diagnosis|occurrence|progression|response|remission|"
    r"hazard|odds|burden)\b",
    re.IGNORECASE,
)
_CONFOUNDER_STRUCTURE_RE = re.compile(
    r"^(history of|prior |baseline )|\b(use|level|levels|treatment|therapy|"
    r"exposure|status|score|index|measurement|measurements)$",
    re.IGNORECASE,
)


def canonical_term(value: str | None) -> str:
    """Return a formatting-insensitive key for deterministic duplicate checks."""
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    text = re.sub(r"[^a-z0-9%+<>=]+", " ", text)
    return " ".join(text.split())


def structured_expression(proposal: dict[str, Any]) -> tuple[bool, str]:
    """Identify phrases that should be modeled as structured data."""
    entry = proposal.get("entry") or {}
    label = str(entry.get("label") or entry.get("code") or "").strip()
    dimension = str(proposal.get("dimension") or "")
    if entry.get("composite"):
        return True, "The proposal already contains explicit composite parts."
    if _CONNECTOR_RE.search(label):
        return True, "The label contains a conjunction or contrast requiring atomic parts."
    if (dimension == "populations" and _POPULATION_HEAD_RE.search(label)
            and _POPULATION_QUALIFIER_RE.search(label)):
        return True, "The population label combines a population head with eligibility or treatment qualifiers."
    if dimension == "outcomes" and _OUTCOME_MEASURE_RE.search(label):
        remaining = _OUTCOME_MEASURE_RE.sub("", label)
        if len(canonical_term(remaining).split()) >= 1:
            return True, "The outcome label combines an outcome entity with a measurement type."
    if dimension == "confounders" and _CONFOUNDER_STRUCTURE_RE.search(label):
        return True, "The confounder label combines a concept with temporal, use, or measurement context."
    return False, ""


def _proposal_label(proposal: dict[str, Any]) -> str:
    entry = proposal.get("entry") or {}
    return str(entry.get("label") or entry.get("code") or "").strip()


def triage_records(
    proposal_records: list[dict[str, Any]],
    evidence_records: dict[str, dict[str, Any]],
    *,
    publication_frequency: int = 5,
) -> list[dict[str, Any]]:
    """Assign exactly one operational category to each proposal."""
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for proposal in proposal_records:
        groups[(str(proposal.get("dimension") or ""),
                canonical_term(_proposal_label(proposal)))].append(proposal)

    duplicate_leaders: dict[tuple[str, str], str] = {}
    for key, members in groups.items():
        leader = sorted(
            members,
            key=lambda item: (
                -(item.get("occurrence_count") or len(item.get("occurrences") or [])),
                str(item.get("proposal_id") or ""),
            ),
        )[0]
        duplicate_leaders[key] = str(leader.get("proposal_id") or "")

    results: list[dict[str, Any]] = []
    for proposal in proposal_records:
        proposal_id = str(proposal.get("proposal_id") or "")
        dimension = str(proposal.get("dimension") or "")
        label = _proposal_label(proposal)
        frequency = int(proposal.get("occurrence_count") or len(proposal.get("occurrences") or []))
        status = str(proposal.get("status") or "")
        conflicts = proposal.get("conflicts") or []
        evidence = evidence_records.get(proposal_id) or {}
        tier = str(evidence.get("review_tier") or (
            "local_exact_reuse" if status == "exact_reused" else "bioportal_evidence_unavailable"
        ))
        key = (dimension, canonical_term(label))
        members = groups[key]
        leader_id = duplicate_leaders[key]
        entry = proposal.get("entry") or {}

        if (tier in AUTO_GROUNDED_TIERS and status != "quarantined"
                and not conflicts and not entry.get("composite")):
            category = "auto_resolved"
            action = "Reuse the local concept or stage the BioPortal-grounded mapping for rapid confirmation."
            basis = evidence.get("review_tier_basis") or proposal.get("reason") or "Deterministic grounded match."
        elif status == "quarantined" or conflicts:
            category = "pipeline_remediation"
            action = "Resolve the proposal collision or quarantine condition in the pipeline."
            basis = proposal.get("reason") or f"{len(conflicts)} recorded conflict(s)."
        elif len(members) > 1 and proposal_id != leader_id:
            category = "auto_merge_duplicate"
            action = f"Merge into proposal {leader_id} after provenance is consolidated."
            basis = "The same canonical label occurs more than once in the same dimension."
        elif dimension == "data_sources":
            category = "data_source_registry"
            action = "Review against the data-source registry and preserve the source name and geography."
            basis = "Data-source names require registry governance instead of biomedical ontology publication."
        else:
            is_structured, structured_basis = structured_expression(proposal)
            if is_structured:
                category = "structured_reprocess"
                action = "Decompose the phrase into an atomic concept plus structured qualifiers."
                basis = structured_basis
            elif frequency >= publication_frequency:
                category = "expert_priority"
                action = "Ask an expert to approve, reject, or redirect this vocabulary candidate."
                basis = f"The unresolved candidate occurs {frequency} times, meeting the publication-review threshold."
            else:
                category = "provisional_run_local"
                action = "Retain as a run-local provisional term and reconsider when evidence accumulates."
                basis = f"The unresolved candidate occurs {frequency} time(s), below the publication-review threshold."

        results.append({
            "proposal_id": proposal_id,
            "proposed_term": label,
            "proposed_code": str(entry.get("code") or ""),
            "dimension": dimension,
            "frequency": frequency,
            "category": category,
            "recommended_action": action,
            "triage_basis": basis,
            "proposal_status": status,
            "conflict_count": len(conflicts),
            "duplicate_group_size": len(members),
            "duplicate_leader_id": leader_id,
            "bioportal_review_tier": tier,
            "bioportal_evidence_basis": str(evidence.get("review_tier_basis") or ""),
            "source_labels": proposal.get("source_labels") or [],
            "synonyms": entry.get("synonyms") or [],
            "definition": entry.get("definition"),
            "crosswalk": entry.get("crosswalk") or {},
            "composite_parts": entry.get("composite") or [],
            "occurrences": proposal.get("occurrences") or [],
            "bioportal": evidence,
        })

    results.sort(key=lambda row: (
        row["category"], -row["frequency"], row["dimension"],
        row["proposed_term"].casefold(), row["proposal_id"],
    ))
    return results


def build_triage(
    proposal_pool: Path,
    bioportal_evidence: Path,
    output: Path,
    *,
    publication_frequency: int = 5,
) -> dict[str, Any]:
    pool = json.loads(proposal_pool.read_text(encoding="utf-8"))
    evidence = json.loads(bioportal_evidence.read_text(encoding="utf-8"))
    active_reference_counts = pool.get("active_reference_counts") or {}
    proposal_records = []
    for proposal_id, source_record in (pool.get("records") or {}).items():
        record = dict(source_record)
        # The proposal journal retains historical occurrences for provenance.
        # Review priority must use references that remain active in the store.
        record["occurrence_count"] = int(active_reference_counts.get(proposal_id, 0))
        proposal_records.append(record)
    rows = triage_records(
        proposal_records,
        evidence.get("records") or {},
        publication_frequency=publication_frequency,
    )
    counts = Counter(row["category"] for row in rows)
    payload = {
        "schema_version": "vocabulary-review-triage-v1",
        "proposal_pool": str(proposal_pool),
        "bioportal_evidence": str(bioportal_evidence),
        "publication_frequency": publication_frequency,
        "record_count": len(rows),
        "active_reference_count": sum(row["frequency"] for row in rows),
        "category_counts": dict(sorted(counts.items())),
        "records": rows,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--proposal-pool", type=Path, required=True)
    parser.add_argument("--bioportal-evidence", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--publication-frequency", type=int, default=5)
    args = parser.parse_args()
    payload = build_triage(
        args.proposal_pool,
        args.bioportal_evidence,
        args.output,
        publication_frequency=max(1, args.publication_frequency),
    )
    print(json.dumps({
        "output": str(args.output),
        "record_count": payload["record_count"],
        "category_counts": payload["category_counts"],
    }, indent=2))


if __name__ == "__main__":
    main()
