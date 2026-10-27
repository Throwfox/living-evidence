"""NORMALIZE runner with field-level recovery and a formal completion gate."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable

from living_evidence.tools.audit import start_run, utc_now, write_artifact
from living_evidence.tools.claim_policy import assess_claim_content, disposition_counts
from living_evidence.tools.claims.curation import active_claim_paths, active_claims_dir
from living_evidence.tools.normalize.normalizer import FieldNormalizer, NormalizerUnreachable
from living_evidence.tools.normalize.governance import (
    DIMENSIONS, ProposalPool, proposal_integrity,
    remove_quarantined_claim_references, vocabulary_identity,
)
from living_evidence.tools.normalize.resilience import (
    INCOMPLETE_DISPOSITIONS, SUCCESS_DISPOSITIONS, breaker_snapshots,
    WorkLedgerJournal, claims_fingerprint, field_work_key,
    load_work_ledger, make_resilient,
    normalizer_identity, save_work_ledger,
)
from living_evidence.tools.normalize.semantic_cache import (
    DECISION_POLICY_VERSION, attach_semantic_cache, compact_semantic_cache,
    semantic_cache_metrics,
)
from living_evidence.tools.normalize.semantic_registry import (
    build_semantic_release, write_review_package,
)
from living_evidence.tools.normalize.validate import validate_controlled_fields
from living_evidence.tools.normalize.vocab import VOCAB_ROOT, Vocab, normalize_alias
from living_evidence.tools.progress import _noop
from living_evidence.tools.review.project import project_corrections
from living_evidence.tools.schema.mdio import read_node, write_node

_FACET_DIMENSION = {
    "population": "populations", "intervention": "interventions",
    "comparator": "comparators", "outcome": "outcomes",
}
_LIST_DIMENSION = ("data_sources", "confounders")
_MISSING_LABELS = {"", "(unspecified)"}


def _is_missing_label(label: str | None) -> bool:
    return label is None or label.strip().casefold() in _MISSING_LABELS


def _hash_json(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _vocabulary_fingerprint(vocab_root: Path | None, dimensions: list[str]) -> str:
    rows = []
    for dim in dimensions:
        path = ((Path(vocab_root) if vocab_root is not None else
                 Path(__file__).resolve().parents[2] / "vocab") / f"{dim}.json")
        try:
            rows.append((dim, hashlib.sha256(path.read_bytes()).hexdigest()))
        except OSError:
            rows.append((dim, "missing"))
    return _hash_json(rows)


def _resolve_code(label: str, dim: str, vocab: Vocab, normalizer: FieldNormalizer, *,
                  proposal_pool: ProposalPool,
                  occurrence: dict[str, Any],
                  decision_identity: dict[str, Any]):
    """Return ``(code, disposition, failure, proposal_id)`` for one field."""
    hit = vocab.match(label)
    if hit:
        return hit.code, "vocab_matched", None, None
    try:
        verdict = normalizer.normalize(label, dim, vocab)
    except NormalizerUnreachable as exc:
        failure_type = getattr(exc, "failure_type", None)
        kind = ("circuit_open" if failure_type == "circuit_open" else
                "invalid" if failure_type == "invalid_response" else "unreachable")
        return None, kind, {
            "failure_type": getattr(exc, "failure_type", "backend_unreachable"),
            "retryable": bool(getattr(exc, "retryable", True)),
            "attempts": getattr(exc, "attempts", None),
            "backend": getattr(exc, "backend", None),
            "model": getattr(exc, "model", None),
            "role": getattr(exc, "role", None),
            "prompt_version": getattr(exc, "prompt_version", None),
            "error": f"{type(exc).__name__}: {exc}"[:500],
        }, None
    if not isinstance(verdict, dict):
        return None, "invalid", {"failure_type": "invalid_response", "retryable": True}, None
    code = verdict.get("code")
    proposed = verdict.get("proposed_new")
    # Some backends occasionally place a genuinely new slug in ``code``
    # instead of ``proposed_new``.  Preserve it as an explicitly provisional,
    # review-gated proposal rather than misclassifying a valid model response as
    # a retryable transport/parse failure.
    if isinstance(code, str) and code.strip() and code not in vocab.entries:
        if not (isinstance(proposed, dict) and proposed.get("code")):
            proposed = {"code": code.strip(), "label": label, "synonyms": []}
        code = None
    if code is None and isinstance(proposed, dict) and proposed.get("code"):
        proposal_decision = {
            **decision_identity,
            "verdict_hash": _hash_json(verdict),
            "semantic_cache_key": (
                normalizer.metrics[-1].get("cache_key")
                if getattr(normalizer, "metrics", None) else None),
            "semantic_cache_disposition": (
                normalizer.metrics[-1].get("cache_disposition")
                if getattr(normalizer, "metrics", None) else None),
        }
        proposal_occurrence = {
            **occurrence,
            "verdict_hash": proposal_decision["verdict_hash"],
            "semantic_cache_key": proposal_decision["semantic_cache_key"],
            "semantic_cache_disposition": proposal_decision["semantic_cache_disposition"],
        }
        admitted = proposal_pool.admit(
            proposed, dimension=dim, source_label=label,
            decision_identity=proposal_decision, occurrence=proposal_occurrence,
        )
        return (admitted["code"], admitted["disposition"], admitted["failure"],
                admitted["proposal_id"])
    if code is None:
        return None, "explicit_unmapped", None, None
    if not isinstance(code, str) or not code.strip() or code not in vocab.entries:
        return None, "invalid", {
            "failure_type": "invalid_vocabulary_code", "retryable": True,
        }, None
    return code, "normalizer_matched", None, None


def _completion_report(store: Path, run_id: str, field_records: list[dict[str, Any]],
                       persistence_failures: int,
                       quarantined_proposal_ids: set[str] | None = None) -> dict[str, Any]:
    quarantined_proposal_ids = set(quarantined_proposal_ids or ())
    incomplete = [r for r in field_records if r["disposition"] in INCOMPLETE_DISPOSITIONS]
    completed = [r for r in field_records if r["disposition"] in SUCCESS_DISPOSITIONS]
    readiness_failures: list[dict[str, Any]] = []
    partial_studies: dict[str, dict[str, Any]] = {}
    for path in sorted((store / "studies").glob("s_*.json")):
        study = read_node(path)
        coverage = getattr(study, "extraction_coverage", None)
        if (isinstance(coverage, dict) and
                coverage.get("coverage_status") == "partial"):
            partial_studies[study.study_id] = coverage
    eligible = ready = provisional_ready = 0
    for path in active_claim_paths(store):
        claim = read_node(path)
        if claim.relevance.disposition != "protocol_specific":
            continue
        eligible += 1
        missing: list[str] = []
        for name in ("population", "intervention", "outcome"):
            facet = getattr(claim, name)
            if facet is None or _is_missing_label(facet.label) or not facet.code:
                missing.append(name)
        comparator = claim.comparator
        if comparator is not None and not _is_missing_label(comparator.label) and not comparator.code:
            missing.append("comparator")
        semantic_review = [
            name for name in ("population", "intervention", "outcome", "comparator")
            if claim.proposal_refs.get(name) in quarantined_proposal_ids
        ]
        partial_coverage = partial_studies.get(claim.study_id)
        invalid_evidence_fields = sorted({span.field for span in claim.evidence
                                          if not span.valid})
        evidence_required = assess_claim_content(claim).disposition == "complete"
        evidence_missing = ([] if not evidence_required or any(
            span.valid and span.field == "finding" for span in claim.evidence)
            else ["finding"])
        if (missing or semantic_review or partial_coverage or invalid_evidence_fields
                or evidence_missing):
            failure = {
                "claim_id": claim.claim_id, "content_key": claim.content_key,
                "required_fields_not_coded": missing,
                "semantic_review_required_fields": semantic_review,
                "invalid_evidence_fields": invalid_evidence_fields,
                "required_evidence_missing": evidence_missing,
            }
            if partial_coverage:
                failure["extraction_coverage"] = {
                    "status": "partial",
                    "successful_chunks": partial_coverage.get("successful_chunks"),
                    "total_chunks": partial_coverage.get("total_chunks"),
                    "failed_chunks": partial_coverage.get("failed_chunks", []),
                }
            readiness_failures.append(failure)
        else:
            ready += 1
            if claim.code_status == "provisional":
                provisional_ready += 1
    technical_complete = not incomplete and persistence_failures == 0
    synthesis_ready = not readiness_failures
    reasons = []
    if not technical_complete:
        reasons.append(f"{len(incomplete)} field/persistence operations incomplete")
    if not synthesis_ready:
        uncoded = sum(bool(f["required_fields_not_coded"]) for f in readiness_failures)
        partial = sum("extraction_coverage" in f for f in readiness_failures)
        invalid_evidence = sum(bool(f["invalid_evidence_fields"])
                               for f in readiness_failures)
        missing_evidence = sum(bool(f["required_evidence_missing"])
                               for f in readiness_failures)
        semantic_review = sum(bool(f["semantic_review_required_fields"])
                              for f in readiness_failures)
        if uncoded:
            reasons.append(f"{uncoded} protocol-specific claims lack required PICO codes")
        if partial:
            reasons.append(
                f"{partial} protocol-specific claims come from partial full-document extraction")
        if invalid_evidence:
            reasons.append(
                f"{invalid_evidence} protocol-specific claims retain invalid source anchors")
        if missing_evidence:
            reasons.append(
                f"{missing_evidence} protocol-specific claims lack exact finding evidence")
        if semantic_review:
            reasons.append(
                f"{semantic_review} protocol-specific claims require semantic proposal adjudication")
    return {
        "schema_version": 1, "run_id": run_id, "written_at": utc_now(),
        "claims_fingerprint": claims_fingerprint(store),
        "technical_completion": {
            "passed": technical_complete, "applicable_fields": len(field_records),
            "completed_fields": len(completed), "incomplete_fields": len(incomplete),
            "persistence_failures": persistence_failures,
            "incomplete_by_disposition": {
                kind: sum(r["disposition"] == kind for r in incomplete)
                for kind in sorted({r["disposition"] for r in incomplete})
            },
        },
        "synthesis_readiness": {
            "passed": synthesis_ready, "protocol_specific_claims": eligible,
            "ready_claims": ready, "provisional_ready_claims": provisional_ready,
            "not_ready_claims": len(readiness_failures),
            "failures": readiness_failures, "tier2_blocks_core_pico": False,
        },
        "completion_gate": {
            "passed": technical_complete and synthesis_ready, "reasons": reasons,
        },
    }


def _pending_active_proposal_ids(store: Path, vocab_root: Path,
                                 current_pool: ProposalPool) -> set[str]:
    """Return unresolved proposal ids still referenced by the active claim set.

    Incremental normalization creates a fresh proposal pool for changed claims.
    The completion gate still has to retain semantic-review obligations created
    by earlier runs.  Published codes disappear from this set as soon as they
    are present in the shared vocabulary.
    """
    known: dict[str, dict[str, Any]] = {}
    for path in sorted((store / "_audit" / "proposal-pools").glob("*.json"),
                       key=lambda value: (value.stat().st_mtime_ns, value.name)):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        known.update(payload.get("records") or {})
    known.update(current_pool.records)
    vocabs = {dimension: Vocab.load(dimension, root=vocab_root, read_only=True)
              for dimension in DIMENSIONS}
    facet_dimensions = {
        "population": "populations", "intervention": "interventions",
        "comparator": "comparators", "outcome": "outcomes",
    }
    pending: set[str] = set()
    for path in active_claim_paths(store):
        try:
            claim = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        for field_path, proposal_id in (claim.get("proposal_refs") or {}).items():
            if field_path in facet_dimensions:
                dimension = facet_dimensions[field_path]
                code = (claim.get(field_path) or {}).get("code")
            else:
                dimension = ("data_sources" if field_path == "rwe.data_source_name"
                             else "confounders")
                code = (claim.get("codes") or {}).get(field_path)
            if code in vocabs[dimension].entries:
                continue
            row = known.get(proposal_id) or {}
            if row.get("status") in {"review_pending", "quarantined"}:
                pending.add(proposal_id)
    return pending


def run_normalize(store_dir, normalizer: FieldNormalizer, vocab_root: Path | None = None, *,
                  on_progress: Callable = _noop, run_config: dict[str, Any] | None = None,
                  claim_ids: set[str] | None = None) -> dict:
    """Normalize all fields and persist enough state to safely resume."""
    store = Path(store_dir)
    run_id, run_dir = start_run(store, "normalize")
    cfg = dict(run_config or {})
    resilience_cfg = cfg.get("resilience", {}) if isinstance(cfg.get("resilience"), dict) else {}
    events: list[dict[str, Any]] = []
    normalizer = make_resilient(
        normalizer, max_attempts=int(resilience_cfg.get("max_attempts", 2)),
        failure_threshold=int(resilience_cfg.get("failure_threshold", 5)),
        cooldown_seconds=float(resilience_cfg.get("cooldown_seconds", 60)),
        backoff_seconds=float(resilience_cfg.get("backoff_seconds", 0.1)),
        max_backoff_seconds=float(resilience_cfg.get("max_backoff_seconds", 1.0)),
        events=events,
    )
    base_normalizer_identity = normalizer_identity(normalizer)
    audit_start = len(getattr(normalizer, "lookup_audit", []))
    counter_start = {name: getattr(normalizer, name, 0) for name in (
        "grounded", "backfilled", "no_match", "no_overlap", "unreachable",
        "not_configured", "fallback_used", "cache_hits", "backfill_candidates")}
    project_corrections(store)
    claims_dir = active_claims_dir(store)
    dimensions = list(DIMENSIONS)
    vocab_root_path = Path(vocab_root) if vocab_root is not None else VOCAB_ROOT
    all_claim_files = sorted(claims_dir.glob("c_*.json"))
    selected_claim_ids = {value.strip() for value in (claim_ids or set()) if value.strip()}
    if selected_claim_ids:
        by_id = {path.stem: path for path in all_claim_files}
        missing_claim_ids = sorted(selected_claim_ids - set(by_id))
        if missing_claim_ids:
            raise ValueError(
                "normalization claim selection contains unknown active claim ids: "
                + ", ".join(missing_claim_ids[:20]))
        claim_files = [by_id[claim_id] for claim_id in sorted(selected_claim_ids)]
    else:
        claim_files = all_claim_files
    normalization_scope = {
        "mode": "selected_claims" if selected_claim_ids else "all_active_claims",
        "claim_ids": sorted(selected_claim_ids),
    }
    vocabs = {dim: Vocab.load(dim, root=vocab_root_path, read_only=True)
              for dim in _FACET_DIMENSION.values()}
    list_vocabs = {dim: Vocab.load(dim, root=vocab_root_path, read_only=True)
                   for dim in _LIST_DIMENSION}
    all_vocabs = {**vocabs, **list_vocabs}
    vocab_identity = vocabulary_identity(vocab_root_path, dimensions)
    vocab_fp = vocab_identity["fingerprint"]
    config_fp = _hash_json({
        "run_config": cfg, "normalizer": base_normalizer_identity,
        "max_attempts": int(resilience_cfg.get("max_attempts", 2)),
        "failure_threshold": int(resilience_cfg.get("failure_threshold", 5)),
        "cooldown_seconds": float(resilience_cfg.get("cooldown_seconds", 60)),
        "backoff_seconds": float(resilience_cfg.get("backoff_seconds", 0.1)),
        "max_backoff_seconds": float(resilience_cfg.get("max_backoff_seconds", 1.0)),
        "normalization_scope": normalization_scope,
    })
    work_ledger = load_work_ledger(store)
    entries = work_ledger["entries"]
    resume_run_id = None
    if (work_ledger.get("active_run_id")
            and work_ledger.get("active_config_fingerprint") == config_fp
            and work_ledger.get("active_vocabulary_fingerprint") == vocab_fp):
        resume_run_id = work_ledger["active_run_id"]
    pool_id = resume_run_id or run_id
    # ``run_id`` identifies this audit attempt. ``pool_id`` identifies the
    # logical normalization run that can span several repair/resume attempts.
    # Ledger rows and run-local proposals must keep the logical id so a second
    # repair pass can reuse work completed by the first repair pass.
    ledger_run_id = pool_id
    proposal_pool = ProposalPool(
        store / "_audit" / "proposal-pools" / f"{pool_id}.json",
        pool_id=pool_id, base_vocabulary=vocab_identity, vocabs=all_vocabs,
    )
    normalizer = attach_semantic_cache(
        normalizer, store=store, run_id=run_id, vocabulary=vocab_identity)
    proposal_decision_identity = {
        "normalizer": base_normalizer_identity,
        "prompt_version": base_normalizer_identity.get("prompt_version"),
        "decision_policy_version": DECISION_POLICY_VERSION,
        "vocabulary_version": vocab_identity["version"],
        "vocabulary_fingerprint": vocab_fp,
        "config_fingerprint": config_fp,
    }
    work_ledger.update({
        "active_run_id": run_id,
        "active_config_fingerprint": config_fp,
        "active_vocabulary_fingerprint": vocab_fp,
        "active_started_at": utc_now(),
    })
    save_work_ledger(store, work_ledger)
    field_records: list[dict[str, Any]] = []
    reused_fields = persistence_failures = 0

    claims_coded = fields_coded = proposed_new = unmapped = needs_review = 0
    fields_attempted = vocab_matched = normalizer_matched = normalizer_unreachable = 0
    codes_assigned = controlled_flagged = circuit_open = invalid = 0
    run_local_overlay_hits = run_local_overlay_ambiguous = 0
    run_local_overlay_proposal_ids: set[str] = set()
    claims_excluded_by_relevance = 0
    relevance_disposition_counts: dict[str, int] = {}
    processed_claims = []
    by_dimension = {dim: {
        "attempted": 0, "vocab_matched": 0, "normalizer_matched": 0,
        "proposed": 0, "run_local_provisional_match": 0,
        "explicit_unmapped": 0, "unreachable": 0,
        "circuit_open": 0, "prior_code_retained_during_outage": 0,
        "proposal_quarantined": 0,
        "missing": 0, "invalid": 0, "not_applicable": 0,
    } for dim in dimensions}

    def count(dim: str, kind: str) -> None:
        by_dimension[dim][kind] += 1

    def record_field(*, claim, field_path: str, dim: str, label: str | None,
                     disposition: str, code: str | None = None,
                     failure: dict[str, Any] | None = None, reused: bool = False,
                     persist: bool = True):
        nonlocal reused_fields
        identity = claim.content_key or claim.claim_id
        key = field_work_key(
            claim_identity=identity, field_path=field_path, dimension=dim, label=label,
            config_fingerprint=config_fp, vocabulary_fingerprint=vocab_fp,
        )
        row = {
            "work_key": key, "run_id": ledger_run_id,
            "attempt_run_id": run_id, "recorded_at": utc_now(),
            "claim_id": claim.claim_id, "claim_identity": identity,
            "field_path": field_path, "dimension": dim,
            "label_sha256": hashlib.sha256((label or "").encode("utf-8")).hexdigest(),
            "normalized_label": normalize_alias(label),
            "input_reference": {"claim_identity": identity, "field_path": field_path,
                                "label_sha256": hashlib.sha256(
                                    (label or "").encode("utf-8")).hexdigest()},
            "config_fingerprint": config_fp, "vocabulary_fingerprint": vocab_fp,
            "disposition": disposition, "code": code, "failure": failure,
            "reused": reused,
        }
        field_records.append(row)
        entries[key] = {k: v for k, v in row.items() if k != "reused"}
        if persist:
            work_journal.append(key, entries[key])
        if reused:
            reused_fields += 1
        return row

    def resolve_field(claim, field_path: str, dim: str, label: str, vocab: Vocab):
        nonlocal run_local_overlay_hits, run_local_overlay_ambiguous
        key = field_work_key(
            claim_identity=claim.content_key or claim.claim_id, field_path=field_path,
            dimension=dim, label=label, config_fingerprint=config_fp,
            vocabulary_fingerprint=vocab_fp,
        )
        prior = entries.get(key)
        identity = claim.content_key or claim.claim_id
        occurrence = {
            "claim_id": claim.claim_id, "claim_identity": identity,
            "field_path": field_path, "work_key": key,
            "label_sha256": hashlib.sha256(label.encode("utf-8")).hexdigest(),
        }
        if (prior and resume_run_id and prior.get("run_id") == resume_run_id
                and prior.get("disposition") in SUCCESS_DISPOSITIONS):
            code = prior.get("code")
            proposal_id = prior.get("proposal_id")
            reusable = (proposal_pool.resolves(proposal_id, code)
                        if prior.get("disposition") == "proposal_quarantined"
                        else (code is None or code in vocab.entries
                              or proposal_pool.resolves(proposal_id, code)))
            if reusable:
                row = record_field(
                    claim=claim, field_path=field_path, dim=dim, label=label,
                    disposition=prior["disposition"], code=code,
                    failure=prior.get("failure"), reused=True, persist=False)
                row["proposal_id"] = proposal_id
                entries[row["work_key"]]["proposal_id"] = proposal_id
                work_journal.append(row["work_key"], entries[row["work_key"]])
                return code, prior["disposition"], prior.get("failure"), proposal_id
        # A repair attempt must not pay the backend again merely because a
        # run-local proposal was quarantined later in the preceding attempt.
        # Re-admit the recorded proposal entry through the current governance
        # rules; its source text and decision provenance are already in the
        # logical run's proposal pool.
        prior_proposal_id = (prior or {}).get("proposal_id")
        prior_proposal = proposal_pool.records.get(prior_proposal_id or "")
        if (prior and resume_run_id and prior.get("run_id") == resume_run_id
                and prior.get("disposition") in {"proposed", "proposal_quarantined"}
                and prior_proposal and prior_proposal.get("status") == "quarantined"):
            admitted = proposal_pool.admit(
                prior_proposal.get("entry") or {}, dimension=dim, source_label=label,
                decision_identity=proposal_decision_identity, occurrence=occurrence)
            code, kind = admitted["code"], admitted["disposition"]
            failure, proposal_id = admitted["failure"], admitted["proposal_id"]
            row = record_field(
                claim=claim, field_path=field_path, dim=dim, label=label,
                disposition=kind, code=code, failure=failure, persist=False)
            row["proposal_id"] = proposal_id
            entries[row["work_key"]]["proposal_id"] = proposal_id
            work_journal.append(row["work_key"], entries[row["work_key"]])
            return code, kind, failure, proposal_id
        # Reuse an unambiguous preferred label or synonym proposed earlier in
        # this logical run. Published-vocabulary ambiguity keeps the field on
        # the normal resolver path. The overlay never mutates the shared vocab.
        if not vocab.alias_matches(label):
            overlay = proposal_pool.match_run_local(
                label, dimension=dim, occurrence=occurrence)
            if overlay and overlay.get("status") == "hit":
                run_local_overlay_hits += 1
                run_local_overlay_proposal_ids.add(overlay["proposal_id"])
                row = record_field(
                    claim=claim, field_path=field_path, dim=dim, label=label,
                    disposition=overlay["disposition"], code=overlay["code"],
                    failure=None, persist=False)
                row["proposal_id"] = overlay["proposal_id"]
                entries[row["work_key"]]["proposal_id"] = overlay["proposal_id"]
                work_journal.append(row["work_key"], entries[row["work_key"]])
                return (overlay["code"], overlay["disposition"], None,
                        overlay["proposal_id"])
            if overlay and overlay.get("status") == "ambiguous":
                run_local_overlay_ambiguous += 1
        code, kind, failure, proposal_id = _resolve_code(
            label, dim, vocab, normalizer, proposal_pool=proposal_pool,
            occurrence=occurrence, decision_identity=proposal_decision_identity)
        row = record_field(claim=claim, field_path=field_path, dim=dim, label=label,
                           disposition=kind, code=code, failure=failure, persist=False)
        row["proposal_id"] = proposal_id
        entries[row["work_key"]]["proposal_id"] = proposal_id
        work_journal.append(row["work_key"], entries[row["work_key"]])
        return code, kind, failure, proposal_id

    # Journal the complete work plan before the first backend call.  A process
    # interruption therefore leaves explicit `pending` rows instead of making
    # unvisited fields disappear from the audit trail.
    for claim_file in claim_files:
        claim = read_node(claim_file)
        planned: list[tuple[str, str, str | None]] = []
        for facet_name, dim in _FACET_DIMENSION.items():
            facet = getattr(claim, facet_name)
            planned.append((facet_name, dim, facet.label if facet else None))
        if claim.rwe is None:
            planned.extend((f"rwe.{dim}", dim, None) for dim in _LIST_DIMENSION)
        else:
            planned.append(("rwe.data_source_name", "data_sources",
                            claim.rwe.data_source_name))
            confounders = [x for x in claim.rwe.confounders if not _is_missing_label(x)]
            if confounders:
                planned.extend((f"rwe.confounders/{i}", "confounders", value)
                               for i, value in enumerate(confounders))
            else:
                planned.append(("rwe.confounders", "confounders", None))
        for field_path, dim, label in planned:
            key = field_work_key(
                claim_identity=claim.content_key or claim.claim_id,
                field_path=field_path, dimension=dim, label=label,
                config_fingerprint=config_fp, vocabulary_fingerprint=vocab_fp)
            prior = entries.get(key)
            if (resume_run_id and prior and prior.get("run_id") == resume_run_id
                    and prior.get("disposition") in SUCCESS_DISPOSITIONS):
                proposal_id = prior.get("proposal_id")
                code = prior.get("code")
                if (prior.get("disposition") != "proposal_quarantined"
                        or proposal_pool.resolves(proposal_id, code)):
                    continue
            entries[key] = {
                "work_key": key, "run_id": ledger_run_id,
                "attempt_run_id": run_id, "recorded_at": utc_now(),
                "claim_id": claim.claim_id,
                "claim_identity": claim.content_key or claim.claim_id,
                "field_path": field_path, "dimension": dim,
                "label_sha256": hashlib.sha256((label or "").encode("utf-8")).hexdigest(),
                "normalized_label": normalize_alias(label),
                "config_fingerprint": config_fp, "vocabulary_fingerprint": vocab_fp,
                "disposition": "pending", "code": None, "failure": None,
            }
    save_work_ledger(store, work_ledger)
    work_journal = WorkLedgerJournal(store)
    total = len(claim_files)
    bucket = max(1, total // 20)
    for index, claim_file in enumerate(claim_files, 1):
        if index % bucket == 0 or index == total:
            on_progress({"phase": "normalize", "i": index, "n": total})
        claim = read_node(claim_file)
        assessment = assess_claim_content(claim)
        policy_reasons = [r for r in claim.review_reasons if not r.startswith("claim content:")]
        if assessment.disposition == "insufficient_content":
            policy_reasons += [f"claim content: {r}" for r in assessment.reasons]
        claim = claim.model_copy(update={
            "content_assessment": assessment, "review_reasons": sorted(set(policy_reasons)),
            "needs_review": bool(policy_reasons),
        })
        disposition = claim.relevance.disposition
        relevance_disposition_counts[disposition] = relevance_disposition_counts.get(disposition, 0) + 1
        processed_claims.append(claim)
        if disposition != "protocol_specific":
            claims_excluded_by_relevance += 1

        coded_any = False
        all_validated = True
        reasons = [r for r in claim.review_reasons if not r.startswith("normalize:")]
        update_facets: dict[str, Any] = {}
        proposal_refs = dict(claim.proposal_refs)
        for facet_name, dim in _FACET_DIMENSION.items():
            facet = getattr(claim, facet_name)
            if facet is None or _is_missing_label(facet.label):
                count(dim, "missing")
                record_field(claim=claim, field_path=facet_name, dim=dim,
                             label=facet.label if facet else None, disposition="missing")
                continue
            fields_attempted += 1
            count(dim, "attempted")
            vocab = vocabs[dim]
            code, kind, failure, proposal_id = resolve_field(
                claim, facet_name, dim, facet.label, vocab)
            if kind == "vocab_matched": vocab_matched += 1
            elif kind == "normalizer_matched": normalizer_matched += 1
            elif kind == "proposed": proposed_new += 1
            elif kind == "explicit_unmapped": unmapped += 1
            elif kind == "invalid": invalid += 1
            elif kind in {"unreachable", "circuit_open"}:
                normalizer_unreachable += 1; circuit_open += int(kind == "circuit_open")
            count(dim, kind)
            if kind in {"unreachable", "circuit_open"}:
                chosen = vocab.entries.get(facet.code) if facet.code else None
                if chosen is not None:
                    field_records[-1]["disposition"] = "prior_code_retained_during_outage"
                    entries[field_records[-1]["work_key"]]["disposition"] = "prior_code_retained_during_outage"
                    work_journal.append(
                        field_records[-1]["work_key"],
                        entries[field_records[-1]["work_key"]])
                    by_dimension[dim][kind] -= 1
                    count(dim, "prior_code_retained_during_outage")
                    if chosen.status != "validated": all_validated = False
                    coded_any = True
                    continue
                if facet.code:
                    update_facets[facet_name] = facet.model_copy(update={"code": None})
                reasons.append(f"normalize: {facet_name} uncoded ({kind})")
                continue
            if kind == "invalid":
                proposal_refs.pop(facet_name, None)
                if facet.code:
                    update_facets[facet_name] = facet.model_copy(update={"code": None})
                reasons.append(f"normalize: {facet_name} returned invalid vocabulary code")
                continue
            if kind == "proposal_quarantined":
                if code is None:
                    proposal_refs.pop(facet_name, None)
                    reasons.append(f"normalize: {facet_name} proposal quarantine lost its isolated code")
                    continue
                proposal_refs[facet_name] = proposal_id
                update_facets[facet_name] = facet.model_copy(update={"code": code})
                coded_any = True
                all_validated = False
                fields_coded += 1
                reasons.append(f"normalize: {facet_name} proposal requires semantic review")
                continue
            if code is None:
                proposal_refs.pop(facet_name, None)
                if facet.code:
                    update_facets[facet_name] = facet.model_copy(update={"code": None})
                reasons.append(f"normalize: {facet_name} label unmapped — {facet.label!r}")
                continue
            if proposal_id:
                proposal_refs[facet_name] = proposal_id
            else:
                proposal_refs.pop(facet_name, None)
            chosen = vocab.entries.get(code)
            if chosen is None or chosen.status != "validated": all_validated = False
            update_facets[facet_name] = facet.model_copy(update={"code": code})
            coded_any = True
            fields_coded += 1

        vreasons = validate_controlled_fields(claim)
        if vreasons:
            controlled_flagged += 1
            reasons += vreasons
        codes = dict(claim.codes)
        if claim.rwe is None:
            for dim in _LIST_DIMENSION:
                count(dim, "not_applicable")
                record_field(claim=claim, field_path=f"rwe.{dim}", dim=dim,
                             label=None, disposition="not_applicable")
        else:
            data_label = claim.rwe.data_source_name
            if _is_missing_label(data_label):
                count("data_sources", "missing")
                record_field(claim=claim, field_path="rwe.data_source_name",
                             dim="data_sources", label=data_label, disposition="missing")
            else:
                fields_attempted += 1; count("data_sources", "attempted")
                code, kind, _, proposal_id = resolve_field(
                    claim, "rwe.data_source_name", "data_sources",
                    data_label, list_vocabs["data_sources"])
                count("data_sources", kind)
                if kind == "vocab_matched": vocab_matched += 1
                elif kind == "normalizer_matched": normalizer_matched += 1
                elif kind == "proposed": proposed_new += 1
                elif kind == "explicit_unmapped": unmapped += 1
                elif kind == "invalid": invalid += 1
                elif kind in {"unreachable", "circuit_open"}:
                    normalizer_unreachable += 1; circuit_open += int(kind == "circuit_open")
                if code:
                    codes["rwe.data_source_name"] = code; codes_assigned += 1
                    if proposal_id:
                        proposal_refs["rwe.data_source_name"] = proposal_id
                    else:
                        proposal_refs.pop("rwe.data_source_name", None)
                    if kind == "proposal_quarantined":
                        reasons.append("normalize: data_source proposal requires semantic review")
                elif kind in {"unreachable", "circuit_open"}:
                    reasons.append(f"normalize: data_source uncoded ({kind})")
                elif kind == "invalid":
                    proposal_refs.pop("rwe.data_source_name", None)
                    codes.pop("rwe.data_source_name", None)
                    reasons.append("normalize: data_source returned invalid vocabulary code")
                else:
                    proposal_refs.pop("rwe.data_source_name", None)
                    codes.pop("rwe.data_source_name", None)
                    reasons.append(f"normalize: data_source unmapped — {data_label!r}")
            confounders = [x for x in claim.rwe.confounders if not _is_missing_label(x)]
            if not confounders:
                count("confounders", "missing")
                record_field(claim=claim, field_path="rwe.confounders", dim="confounders",
                             label=None, disposition="missing")
            for ordinal, confounder in enumerate(confounders):
                fields_attempted += 1; count("confounders", "attempted")
                path = f"rwe.confounders/{ordinal}"
                code_path = f"rwe.confounders/{confounder}"
                code, kind, _, proposal_id = resolve_field(
                    claim, path, "confounders", confounder,
                    list_vocabs["confounders"])
                count("confounders", kind)
                if kind == "vocab_matched": vocab_matched += 1
                elif kind == "normalizer_matched": normalizer_matched += 1
                elif kind == "proposed": proposed_new += 1
                elif kind == "explicit_unmapped": unmapped += 1
                elif kind == "invalid": invalid += 1
                elif kind in {"unreachable", "circuit_open"}:
                    normalizer_unreachable += 1; circuit_open += int(kind == "circuit_open")
                if code:
                    codes[code_path] = code; codes_assigned += 1
                    if proposal_id:
                        proposal_refs[code_path] = proposal_id
                    else:
                        proposal_refs.pop(code_path, None)
                    if kind == "proposal_quarantined":
                        reasons.append(
                            f"normalize: confounder proposal requires semantic review — {confounder!r}")
                elif kind in {"unreachable", "circuit_open"}:
                    reasons.append(f"normalize: confounder uncoded ({kind})")
                elif kind == "invalid":
                    proposal_refs.pop(code_path, None)
                    codes.pop(code_path, None)
                    reasons.append(f"normalize: confounder returned invalid vocabulary code — {confounder!r}")
                else:
                    proposal_refs.pop(code_path, None)
                    codes.pop(code_path, None)
                    reasons.append(f"normalize: confounder unmapped — {confounder!r}")

        if coded_any: claims_coded += 1
        update = dict(update_facets)
        update["code_status"] = "validated" if coded_any and all_validated else "provisional"
        if codes != claim.codes: update["codes"] = codes
        if proposal_refs != claim.proposal_refs: update["proposal_refs"] = proposal_refs
        final_reasons = sorted(set(reasons))
        update["needs_review"] = bool(final_reasons)
        update["review_reasons"] = final_reasons
        if final_reasons: needs_review += 1
        claim = claim.model_copy(update=update)
        try:
            write_node(claim, claim_file)
        except OSError as exc:
            persistence_failures += 1
            record_field(claim=claim, field_path="__claim_write__", dim="persistence",
                         label=None, disposition="persistence_failure",
                         failure={"failure_type": "persistence_failure", "retryable": True,
                                  "error": f"{type(exc).__name__}: {exc}"})

    for metrics in by_dimension.values():
        metrics["resolved"] = (
            metrics["vocab_matched"] + metrics["normalizer_matched"]
            + metrics["proposed"] + metrics["run_local_provisional_match"])
        metrics["denominator"] = metrics["attempted"]
        metrics["resolution_denominator"] = metrics["attempted"]
        metrics["source_denominator"] = metrics["attempted"] + metrics["missing"]
        metrics["reachable_denominator"] = metrics["attempted"] - metrics["unreachable"] - metrics["circuit_open"]

    seen_work_keys = {row["work_key"] for row in field_records}
    pending_rows = [
        {**row, "reused": False}
        for row in entries.values()
        if row.get("run_id") == ledger_run_id and row.get("disposition") == "pending"
        and row.get("work_key") not in seen_work_keys
    ]
    field_records.extend(pending_rows)
    proposal_pool.compact()
    quarantined_claims_cleared = remove_quarantined_claim_references(
        store, proposal_pool)
    proposal_delta = proposal_pool.write_delta(run_dir / "proposed-vocabulary-delta.json")
    semantic_release = build_semantic_release(
        vocab_root_path, proposal_delta=proposal_delta)
    semantic_package = write_review_package(
        run_dir / "semantic-reconciliation-review.json", semantic_release)
    write_artifact(run_dir / "proposal-pool.json", proposal_pool.data)
    integrity = proposal_integrity(store, vocab_root_path, proposal_pool)
    write_artifact(run_dir / "proposal-integrity.json", integrity)
    for failure in integrity["failures"]:
        field_records.append({
            "work_key": _hash_json(failure), "run_id": run_id,
            "recorded_at": utc_now(), "claim_id": failure.get("claim_id"),
            "claim_identity": failure.get("claim_id"),
            "field_path": failure.get("field_path"), "dimension": "proposal",
            "label_sha256": None, "normalized_label": None,
            "input_reference": {"proposal_id": failure.get("proposal_id")},
            "config_fingerprint": config_fp, "vocabulary_fingerprint": vocab_fp,
            "disposition": "proposal_integrity_failure", "code": failure.get("code"),
            "proposal_id": failure.get("proposal_id"), "failure": failure,
            "reused": False,
        })
    quarantined_proposal_ids = _pending_active_proposal_ids(
        store, vocab_root_path, proposal_pool)
    completion = _completion_report(
        store, run_id, field_records, persistence_failures,
        quarantined_proposal_ids=quarantined_proposal_ids)
    write_artifact(store / "normalization-completion.json", completion)
    write_artifact(run_dir / "normalization-completion.json", completion)
    breaker_state = breaker_snapshots(normalizer)
    cache_metrics = semantic_cache_metrics(normalizer)
    cache_hits = sum(row["cache_disposition"] in {"persistent_hit", "run_hit"}
                     for row in cache_metrics)
    persistent_cache_hits = sum(row["cache_disposition"] == "persistent_hit"
                                for row in cache_metrics)
    run_cache_hits = sum(row["cache_disposition"] == "run_hit"
                         for row in cache_metrics)
    cache_misses = sum(row["cache_disposition"] == "miss" for row in cache_metrics)
    pool_summary = proposal_pool.summary()
    retry_failures = sum(e.get("disposition") == "failure" for e in events)
    result = {
        "normalization_scope": normalization_scope["mode"],
        "claims_selected": len(claim_files),
        "active_claims_total": len(all_claim_files),
        "claims_coded": claims_coded, "fields_coded": fields_coded,
        "proposed_new": proposed_new, "unmapped": unmapped, "explicit_unmapped": unmapped,
        "missing": sum(x["missing"] for x in by_dimension.values()), "invalid": invalid,
        "matched": vocab_matched + normalizer_matched, "fields_attempted": fields_attempted,
        "vocab_matched": vocab_matched, "normalizer_matched": normalizer_matched,
        "run_local_overlay_hits": run_local_overlay_hits,
        "run_local_overlay_avoided_calls": run_local_overlay_hits,
        "run_local_overlay_ambiguous": run_local_overlay_ambiguous,
        "run_local_overlay_proposal_ids": sorted(run_local_overlay_proposal_ids),
        "normalizer_unreachable": normalizer_unreachable, "circuit_open": circuit_open,
        "retry_failures": retry_failures, "resumed_fields": reused_fields,
        "pending_fields": len(pending_rows),
        "persistence_failures": persistence_failures, "codes_assigned": codes_assigned,
        "controlled_flagged": controlled_flagged,
        "claims_excluded_by_relevance": claims_excluded_by_relevance,
        "relevance_disposition_counts": relevance_disposition_counts,
        "claim_dispositions": disposition_counts(processed_claims),
        "needs_review": needs_review, "by_dimension": by_dimension,
        "technical_complete": completion["technical_completion"]["passed"],
        "synthesis_ready": completion["synthesis_readiness"]["passed"],
        "completion_gate_passed": completion["completion_gate"]["passed"],
        "completion_gate_reasons": completion["completion_gate"]["reasons"],
        "vocabulary_identity": vocab_identity,
        "semantic_cache": {
            "hits": cache_hits, "persistent_hits": persistent_cache_hits,
            "run_hits": run_cache_hits, "misses": cache_misses,
            "avoided_calls": sum(bool(row["avoided_call"]) for row in cache_metrics),
            "prompt_characters_estimated_on_misses": sum(
                row["prompt_characters_estimated"] for row in cache_metrics
                if row["cache_disposition"] == "miss"),
            "prompt_tokens_estimated_on_misses": sum(
                row["prompt_tokens_estimated"] for row in cache_metrics
                if row["cache_disposition"] == "miss"),
        },
        "proposal_pool": pool_summary,
        "quarantined_claims_cleared": quarantined_claims_cleared,
        "quarantined_claims_isolated": quarantined_claims_cleared,
        "proposal_quarantined": sum(
            values.get("proposal_quarantined", 0) for values in by_dimension.values()),
        "proposal_delta_id": proposal_delta["delta_id"],
        "semantic_reconciliation": {
            "release_id": semantic_release.release_id,
            "concepts": len(semantic_release.concepts),
            "dimension_bindings": len(semantic_release.bindings),
            "candidate_relations": len(semantic_release.relations),
            "review_pending": sum(row.status == "review_pending"
                                  for row in semantic_release.relations),
            "publication_enabled": semantic_package["publication_enabled"],
        },
        "proposal_integrity": integrity,
        "run_id": run_id,
    }
    grounded = getattr(normalizer, "grounded", None)
    if grounded is not None: result["bioportal_grounded"] = grounded - counter_start["grounded"]
    backfilled = getattr(normalizer, "backfilled", None)
    if backfilled is not None: result["crosswalk_backfilled"] = backfilled - counter_start["backfilled"]
    backfill_candidates = getattr(normalizer, "backfill_candidates", None)
    if backfill_candidates is not None:
        result["crosswalk_backfill_candidates"] = (
            backfill_candidates - counter_start["backfill_candidates"])
    for attr, key in (("no_match", "bioportal_no_match"), ("no_overlap", "bioportal_no_overlap"),
                      ("unreachable", "bioportal_unreachable"),
                      ("not_configured", "bioportal_not_configured"),
                      ("fallback_used", "bioportal_fallback_used"),
                      ("cache_hits", "bioportal_cache_hits")):
        value = getattr(normalizer, attr, None)
        if value is not None: result[key] = value - counter_start[attr]
    lookup_history = getattr(normalizer, "lookup_audit", None)
    if lookup_history is not None:
        lookup_audit = lookup_history[audit_start:]
        write_artifact(run_dir / "bioportal-lookups.json", lookup_audit)
        skipped_not_configured = sum(
            x.get("service_disposition") == "not_configured" for x in lookup_audit)
        attempted = len(lookup_audit) - skipped_not_configured
        reachable = sum(x.get("service_disposition") in {"found", "no_match"}
                        for x in lookup_audit)
        grounded_count = sum(x.get("final_disposition") == "grounded" for x in lookup_audit)
        result["bioportal_crosswalk_coverage"] = {
            "configured": skipped_not_configured == 0,
            "attempted": attempted, "skipped_not_configured": skipped_not_configured,
            "reachable": reachable, "grounded": grounded_count,
            "grounded_over_all": grounded_count / attempted if attempted else None,
            "grounded_over_reachable": grounded_count / reachable if reachable else None,
        }
    write_artifact(run_dir / "field-ledger.json", field_records)
    write_artifact(run_dir / "normalizer-call-events.json", events)
    write_artifact(run_dir / "semantic-cache-metrics.json", cache_metrics)
    write_artifact(run_dir / "circuit-breakers.json", breaker_state)
    write_artifact(run_dir / "result.json", result)
    compact_semantic_cache(store)
    if completion["technical_completion"]["passed"]:
        work_ledger.update({
            "active_run_id": None, "active_config_fingerprint": None,
            "active_vocabulary_fingerprint": None, "active_started_at": None,
        })
    else:
        work_ledger.update({
            "active_run_id": ledger_run_id,
            "active_config_fingerprint": config_fp,
            "active_vocabulary_fingerprint": vocab_fp,
            "active_started_at": work_ledger.get("active_started_at") or utc_now(),
        })
    work_ledger.update({"last_completed_run_id": run_id,
                        "last_completed_at": utc_now()})
    work_journal.close()
    save_work_ledger(store, work_ledger)
    return result
