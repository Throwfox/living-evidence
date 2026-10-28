"""Build a traceable active claim set while preserving every raw claim.

The raw ``claims/`` directory remains immutable input.  Applying curation writes
retained copies to ``curated_claims/`` plus a complete lineage receipt.  The
policy is deterministic and can be dry-run before any files are written.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from living_evidence.tools.claim_policy import synthesis_route
from living_evidence.tools.claims.role import claim_role
from living_evidence.tools.schema.mdio import read_node, write_node


POLICY_VERSION = "claim-curation-v1"
ACTIVE_MANIFEST = "claim-curation.json"
CURATED_DIR = "curated_claims"
DEFAULT_ROLES = frozenset({"primary", "secondary", "subgroup"})

_PREMATCH = re.compile(
    r"(?:\bpre[ -]?(?:propensity score |psm )?match(?:ing|ed)?\b|"
    r"\bpre[ -]?psm\b|\bbefore (?:propensity score )?match(?:ing|ed)?\b|"
    r"\bprior to (?:propensity score )?match(?:ing|ed)?\b|\bunmatched\b)",
    re.IGNORECASE,
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _direct_prematch_fields(claim) -> list[str]:
    """Return claim-owned fields that explicitly identify a pre-match estimate.

    General methods text, cohort-size parentheticals, and the word ``unadjusted``
    are intentionally outside this detector.  Those signals also occur in valid
    post-match analyses.
    """
    attrs = claim.estimate_attributes
    matched: list[str] = []
    analysis_id = (attrs.analysis_id or "").replace("_", " ")
    if analysis_id and _PREMATCH.search(analysis_id):
        matched.append("estimate_attributes.analysis_id")

    def population_is_prematch(value: str | None) -> bool:
        text = (value or "").replace("_", " ").strip()
        if not text:
            return False
        if re.search(r"\bunmatched\b", text, re.IGNORECASE):
            return True
        return bool(re.search(
            r"^(?:pre[ -]?(?:psm|matching)|before (?:propensity score )?matching|"
            r"prior to (?:propensity score )?matching)|"
            r"\b(?:whole|overall) cohort\b.{0,60}\bbefore (?:propensity score )?matching\b",
            text,
            re.IGNORECASE,
        ))

    if population_is_prematch(attrs.analysis_population):
        matched.append("estimate_attributes.analysis_population")
    if claim.estimand is not None and population_is_prematch(
            claim.estimand.analysis_population):
        matched.append("estimand.analysis_population")
    if claim.finding is not None:
        quote = claim.finding.quote or ""
        if re.search(
            r"\b(?:before|prior to) (?:propensity score )?match(?:ing|ed)?\b",
            quote,
            re.IGNORECASE,
        ):
            matched.append("finding.quote")
    return matched


def _scientific_payload(claim) -> dict[str, Any]:
    """Fields that must agree before two records can be auto-deduplicated."""
    data = claim.model_dump(mode="json")
    return {
        name: data.get(name)
        for name in (
            "study_id", "frame", "intervention", "comparator", "outcome",
            "population", "estimand", "estimate_attributes", "rwe", "rct",
            "finding", "evidence",
        )
    }


def _exact_signature(claim) -> str:
    raw = json.dumps(
        _scientific_payload(claim), sort_keys=True, ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _base_disposition(claim, roles: frozenset[str], *,
                      human_verdict: str | None = None) -> tuple[str, str]:
    route, route_reason = synthesis_route(claim, human_verdict=human_verdict)
    if route is None:
        return "excluded_existing_policy", route_reason
    prematch_fields = _direct_prematch_fields(claim)
    if prematch_fields:
        return "excluded_pre_matching_estimate", ", ".join(prematch_fields)
    role = claim_role(claim)
    if role not in roles:
        return "excluded_analysis_role", role
    return "retained", f"eligible:{role}"


def build_claim_curation(
    store_dir: str | Path,
    *,
    apply: bool = False,
    roles: frozenset[str] = DEFAULT_ROLES,
    now: str | None = None,
    review_slug: str | None = None,
) -> dict[str, Any]:
    """Classify raw claims and optionally materialize the curated claim set."""
    store = Path(store_dir).expanduser().resolve(strict=False)
    raw_dir = store / "claims"
    paths = sorted(raw_dir.glob("c_*.json"))
    from living_evidence.tools.review.overlay import Overlay, apply_to_claim

    overlay = Overlay.load(store / "reviews" / f"{review_slug or store.name}.json")
    rows = []
    human_verdicts: dict[int, str | None] = {}
    for path in paths:
        raw_claim = read_node(path)
        projected_claim, verdict = apply_to_claim(raw_claim, overlay)
        rows.append((path, projected_claim))
        human_verdicts[id(projected_claim)] = verdict
    timestamp = now or _now()
    run_id = f"claim-curation-{timestamp.replace(':', '').replace('-', '')}-{uuid4().hex[:8]}"

    entries: list[dict[str, Any]] = []
    retained: list[tuple[Path, Any]] = []
    exact_groups: dict[str, list[tuple[Path, Any]]] = defaultdict(list)
    initial: dict[str, tuple[str, str]] = {}
    for path, claim in rows:
        disposition, reason = _base_disposition(
            claim, roles, human_verdict=human_verdicts[id(claim)])
        initial[claim.claim_id] = (disposition, reason)
        if disposition == "retained":
            exact_groups[_exact_signature(claim)].append((path, claim))

    duplicate_of: dict[str, str] = {}
    for group in exact_groups.values():
        if len(group) < 2:
            continue
        ordered = sorted(group, key=lambda item: item[1].claim_id)
        representative = ordered[0][1].claim_id
        for _path, claim in ordered[1:]:
            duplicate_of[claim.claim_id] = representative

    for path, claim in rows:
        disposition, reason = initial[claim.claim_id]
        active_claim_id: str | None = None
        if claim.claim_id in duplicate_of:
            disposition = "merged_exact_duplicate"
            active_claim_id = duplicate_of[claim.claim_id]
            reason = f"exact scientific payload duplicate of {active_claim_id}"
        elif disposition == "retained":
            active_claim_id = claim.claim_id
            retained.append((path, claim))
        entries.append({
            "raw_claim_id": claim.claim_id,
            "raw_path": path.relative_to(store).as_posix(),
            "raw_sha256": _sha256(path),
            "active_claim_id": active_claim_id,
            "disposition": disposition,
            "reason": reason,
            "analysis_role": claim_role(claim),
            "human_verdict": human_verdicts[id(claim)],
        })

    dispositions = Counter(item["disposition"] for item in entries)
    raw_roles = Counter(claim_role(claim) for _, claim in rows)
    retained_roles = Counter(claim_role(claim) for _, claim in retained)
    receipt: dict[str, Any] = {
        "schema_version": 1,
        "policy_version": POLICY_VERSION,
        "run_id": run_id,
        "created_at": timestamp,
        "applied": bool(apply),
        "store": str(store),
        "raw_claims_dir": "claims",
        "active_claims_dir": CURATED_DIR,
        "included_roles": sorted(roles),
        "counts": {
            "raw_claims": len(rows),
            "curated_claims": len(retained),
            "reduction": len(rows) - len(retained),
            "reduction_percent": round(
                ((len(rows) - len(retained)) / len(rows) * 100) if rows else 0.0, 2),
            "dispositions": dict(sorted(dispositions.items())),
            "raw_roles": dict(sorted(raw_roles.items())),
            "curated_roles": dict(sorted(retained_roles.items())),
        },
        "lineage": entries,
    }

    if not apply:
        return receipt

    staging = store / f".{CURATED_DIR}.staging-{uuid4().hex[:8]}"
    target = store / CURATED_DIR
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    for _source_path, claim in retained:
        write_node(claim, staging / f"{claim.claim_id}.json")

    if target.exists():
        archive = store / "_audit" / "claim-curation" / "superseded" / run_id
        archive.parent.mkdir(parents=True, exist_ok=True)
        target.replace(archive)
    staging.replace(target)

    audit_dir = store / "_audit" / "claim-curation"
    audit_dir.mkdir(parents=True, exist_ok=True)
    receipt_path = audit_dir / f"{run_id}.json"
    receipt_path.write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    manifest = {
        "schema_version": 1,
        "policy_version": POLICY_VERSION,
        "active": True,
        "run_id": run_id,
        "created_at": timestamp,
        "raw_claims_dir": "claims",
        "active_claims_dir": CURATED_DIR,
        "receipt": receipt_path.relative_to(store).as_posix(),
        "counts": receipt["counts"],
    }
    (store / ACTIVE_MANIFEST).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return receipt


def active_claims_dir(store_dir: str | Path) -> Path:
    """Resolve the curated set when a complete active manifest is present."""
    store = Path(store_dir)
    manifest_path = store / ACTIVE_MANIFEST
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            manifest = {}
        candidate = store / str(manifest.get("active_claims_dir") or "")
        expected = ((manifest.get("counts") or {}).get("curated_claims"))
        if manifest.get("active") is True and candidate.is_dir():
            paths = list(candidate.glob("c_*.json"))
            if expected is None or len(paths) == expected:
                return candidate
    return store / "claims"


def active_claim_paths(store_dir: str | Path) -> list[Path]:
    return sorted(active_claims_dir(store_dir).glob("c_*.json"))
