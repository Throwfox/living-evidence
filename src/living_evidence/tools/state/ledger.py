"""Pydantic run-ledger model + pure mutation helpers.

The ledger persists to `<store>/state.json` (see io.py). All date-stamping
helpers take an injected `now` ISO-8601 string so callers (CLI) pass the real
clock and tests pass a fixed value.
"""
from __future__ import annotations

import json
from enum import Enum

from pydantic import BaseModel, Field

# vocab_promote and review are optional, written on demand by their record_*
# helpers (not pre-initialized to pending for projects that never run them).
PHASES = ("find", "digest", "gate", "judge", "extract", "fidelity",
          "normalize", "aggregate", "mismatch")

# Extraction schema generation. Bump when the extracted field set changes so the
# re-extraction trigger (P5) re-runs studies extracted under an older schema.
# 2 = Tier-1 (GRADE/Synthesis/RWE/estimand/code_list) + Tier-2 (RCTMethods/Transparency).
# 3 = claim-level relevance, minimum-content/evidence type, and cause-specific verification.
SCHEMA_VERSION = 4  # v4: source-linked full-document chunk extraction (EXT-001)


class PhaseStatus(str, Enum):
    pending = "pending"
    running = "running"   # reserved for long-running/async phases (not set yet)
    done = "done"
    blocked = "blocked"


class Picos(BaseModel):
    population: str | None = None
    intervention: str | None = None
    comparator: str | None = None
    outcome: str | None = None
    study_design: str | None = None


class ProtocolVersion(BaseModel):
    version: int
    research_question: str
    picos: Picos
    inclusion: list[str] = Field(default_factory=list)
    exclusion: list[str] = Field(default_factory=list)
    scope_string: str


class Protocol(BaseModel):
    research_question: str
    picos: Picos
    inclusion: list[str] = Field(default_factory=list)
    exclusion: list[str] = Field(default_factory=list)
    scope_string: str
    version: int = 1
    history: list[ProtocolVersion] = Field(default_factory=list)


class PhaseState(BaseModel):
    status: PhaseStatus = PhaseStatus.pending
    counts: dict[str, int] = Field(default_factory=dict)
    last_run: str | None = None


class Decision(BaseModel):
    date: str
    actor: str
    note: str


class LineageEvent(BaseModel):
    date: str
    kind: str
    detail: str


class Checkpoint(BaseModel):
    phase: str
    version: int
    timestamp: str
    config: dict[str, object] = Field(default_factory=dict)
    counts: dict[str, object] = Field(default_factory=dict)
    note: str | None = None


class ProjectState(BaseModel):
    store_path: str
    project_name: str | None = None
    query: str | None = None
    created: str
    updated: str
    protocol: Protocol | None = None
    phases: dict[str, PhaseState] = Field(default_factory=dict)
    decisions: list[Decision] = Field(default_factory=list)
    lineage: list[LineageEvent] = Field(default_factory=list)
    watermarks: dict[str, str] = Field(default_factory=dict)  # source -> last-pull UTC date (P5)
    checkpoints: list[Checkpoint] = Field(default_factory=list)
    active_checkpoints: dict[str, int] = Field(default_factory=dict)
    protocol_changed_at: str | None = None
    dashboard_protocol_version: int | None = None
    # Money: an optional cap on what this project may spend on model calls, and
    # what command-line runs have spent so far, by command (USD).
    budget_usd: float | None = None
    spend_usd: dict[str, float] = Field(default_factory=dict)
    # The grouping profile this project's synthesis uses: a shipped name or a
    # path, remembered from the last `code` or `synthesize` that named one.
    synthesis_profile: str | None = None
    demo_mode: bool = False
    demo_description: str | None = None
    demo_kind: str | None = None
    demo_replay_source: str | None = None
    demo_replay_source_project: str | None = None
    demo_replay_source_checkpoint: str | None = None
    demo_replay_stage: str | None = None


def new_state(store_path: str, now: str, query: str | None = None,
              project_name: str | None = None) -> ProjectState:
    """Fresh ledger: all phases pending except `extract` (blocked until P2)."""
    phases = {p: PhaseState(status=PhaseStatus.pending) for p in PHASES}
    phases["extract"] = PhaseState(status=PhaseStatus.blocked)
    return ProjectState(store_path=str(store_path), project_name=project_name, query=query,
                        created=now, updated=now, phases=phases)


def invalidate_protocol_results(state: ProjectState, now: str) -> None:
    """Retain evidence and counts, but require fresh runs under the changed plan."""
    state.protocol_changed_at = now
    state.dashboard_protocol_version = None
    state.watermarks.clear()
    for name, phase in state.phases.items():
        phase.status = PhaseStatus.blocked if name == "extract" else PhaseStatus.pending


def set_protocol(state: ProjectState, protocol: Protocol, now: str) -> Protocol:
    """Install a protocol: bump version, archive the prior to history, log lineage.

    The supplied `protocol` object is mutated in place (its version + history are set).
    """
    if state.protocol is not None:
        old = state.protocol
        fields = ("research_question", "picos", "inclusion", "exclusion", "scope_string")
        if any(getattr(old, key) != getattr(protocol, key) for key in fields):
            invalidate_protocol_results(state, now)
        protocol.version = old.version + 1
        protocol.history = old.history + [ProtocolVersion(
            version=old.version, research_question=old.research_question,
            picos=old.picos, inclusion=old.inclusion, exclusion=old.exclusion,
            scope_string=old.scope_string)]
    else:
        protocol.version = 1
        protocol.history = []
    state.protocol = protocol
    state.lineage.append(LineageEvent(date=now, kind="intent-bump",
                                      detail=f"protocol v{protocol.version}"))
    state.updated = now
    return protocol


def record_watermark(state: ProjectState, source: str, date: str, now: str) -> None:
    """Set the per-source incremental-pull watermark (P5). `date` is the UTC
    date (YYYY-MM-DD) through which `source` has now been pulled."""
    state.watermarks[source] = date
    state.updated = now


def add_decision(state: ProjectState, note: str, actor: str, now: str) -> None:
    state.decisions.append(Decision(date=now, actor=actor, note=note))
    state.updated = now


def record_run(state: ProjectState, result: dict, now: str) -> None:
    """Map a run_find_digest result dict onto the find/digest/judge/gate phases."""
    total = result.get("total", 0)
    state.phases["find"] = PhaseState(
        status=PhaseStatus.done,
        counts={"studies": total, "trials": result.get("trials", 0)}, last_run=now)
    state.phases["digest"] = PhaseState(status=PhaseStatus.done, last_run=now)  # no per-item counts
    state.phases["judge"] = PhaseState(
        status=PhaseStatus.done,
        counts={"screened": total, "rejected": result.get("rejected", 0)}, last_run=now)
    state.phases["gate"] = PhaseState(
        status=PhaseStatus.done,
        counts={"accepted": result.get("accepted", 0), "queued": result.get("queued", 0),
                "flagged": result.get("flagged", 0)},
        last_run=now)
    state.lineage.append(LineageEvent(date=now, kind="run", detail=json.dumps(result)))
    state.updated = now


def record_fulltext_acquisition(state: ProjectState, result: dict, now: str) -> None:
    """Record source recovery without marking extraction or review complete."""
    phase = state.phases.setdefault("extract", PhaseState())
    if result.get("selected_study_ids") is None:
        phase.counts.update({
            "fulltext_verified": result.get("fulltext_verified", 0),
            "fulltext_pending_extraction": result.get("pending_extraction", 0),
            "needs_fulltext": len(result.get("needs_fulltext", [])),
            "fulltext_errors": len(result.get("fulltext_errors", [])),
            "fulltext_tdm_only": result.get("fulltext_recovery_disposition_counts", {}).get("tdm_only", 0),
        })
    state.lineage.append(LineageEvent(date=now, kind="fulltext_acquisition", detail=json.dumps(
        {k: v for k, v in result.items() if k not in (
            "needs_fulltext", "fulltext_errors", "fulltext_resolutions")})))
    state.updated = now


def record_extract(state: ProjectState, result: dict, now: str, *,
                   one_study: bool = False) -> None:
    """Map a run_extract result onto the extract phase (unblocks it). A run of chosen
    studies (`one_study`) is only added to the history: its counts are not the project's."""
    dispositions = result.get("fulltext_disposition_counts", {})
    previous = state.phases.get("extract")
    state.phases["extract"] = PhaseState(
        status=(PhaseStatus.blocked if result.get("fulltext_errors")
                else PhaseStatus.done),
        counts={"studies_extracted": result.get("studies_extracted", 0),
                "skipped": result.get("skipped", 0),
                "claims": result.get("claims", 0),
                "flagged_claims": result.get("flagged_claims", 0),
                "verify_mismatches": result.get("verify_mismatches", 0),
                "verifier_technical_failures": result.get("verifier_technical_failures", 0),
                "verification_attempted": result.get("verification_attempted", 0),
                "verification_evaluable": result.get("verification_evaluable", 0),
                "claim_id_collision_claims": result.get("claim_id_collision_claims", 0),
                "store_integrity_errors": result.get("store_integrity_errors", 0),
                "needs_fulltext": len(result.get("needs_fulltext", [])),
                "pmc_errors": len(result.get("pmc_errors", [])),
                "fulltext_errors": len(result.get("fulltext_errors", [])),
                "source_identity_quarantined_claims": result.get(
                    "source_identity_quarantined_claims", 0),
                "fulltext_verified": sum(dispositions.get(key, 0) for key in (
                    "pmc_verified", "pmc_cloud_verified", "doi_oa_verified",
                    "openalex_oa_verified", "identity_verified",
                    "local_user_attested")),
                "fulltext_identity_mismatch": dispositions.get("identity_mismatch", 0),
                "fulltext_identity_ambiguous": dispositions.get("identity_ambiguous", 0),
                "fulltext_license_ambiguous": dispositions.get("license_ambiguous", 0),
                "fulltext_tdm_only": result.get("fulltext_recovery_disposition_counts", dispositions).get("tdm_only", 0),
                "fulltext_access_denied": dispositions.get("access_denied", 0),
                "fulltext_oa_landing_only": dispositions.get("oa_landing_only", 0),
                "fulltext_closed_access": dispositions.get("closed_access", 0),
                "fulltext_invalid": dispositions.get("invalid_fulltext", 0),
                # This run read only stored full text: it was no search for more.
                **({"fulltext_not_sought": 1} if result.get("looked_online") is False else {})},
        last_run=now)
    if one_study and previous is not None:
        state.phases["extract"] = previous
    state.lineage.append(LineageEvent(date=now, kind="extract", detail=json.dumps(
        {k: v for k, v in result.items()
         if k not in ("needs_fulltext", "pmc_errors", "fulltext_errors",
                      "fulltext_resolutions")})))
    state.updated = now


def record_fidelity(state: ProjectState, result: dict, now: str) -> None:
    """Map a run_fidelity result onto the fidelity phase."""
    state.phases["fidelity"] = PhaseState(
        status=PhaseStatus.done,
        counts={k: int(result.get(k, 0)) for k in
                ("studies", "checked", "numbers", "matched", "missing", "different",
                 "one_group", "words_only", "no_full_text", "asked")},
        last_run=now)
    state.lineage.append(LineageEvent(date=now, kind="fidelity", detail=json.dumps(result)))
    state.updated = now


def record_normalize(state: ProjectState, result: dict, now: str) -> None:
    """Map a run_normalize result onto the normalize phase."""
    state.phases["normalize"] = PhaseState(
        status=(PhaseStatus.done if result.get("completion_gate_passed") is True
                else PhaseStatus.blocked),
        counts={k: result.get(k, 0) for k in
                ("claims_coded", "fields_coded", "fields_attempted",
                 "vocab_matched", "normalizer_matched", "normalizer_unreachable",
                 "circuit_open", "retry_failures", "resumed_fields",
                 "pending_fields", "persistence_failures",
                 "proposed_new", "unmapped", "needs_review",
                 "claims_excluded_by_relevance",
                 "missing", "invalid", "explicit_unmapped",
                 "bioportal_grounded", "bioportal_no_match",
                 "bioportal_no_overlap", "bioportal_unreachable",
                 "bioportal_fallback_used", "bioportal_cache_hits")},
        last_run=now)
    state.lineage.append(LineageEvent(date=now, kind="normalize", detail=json.dumps(result)))
    state.updated = now


def record_aggregate(state: ProjectState, result: dict, now: str) -> None:
    """Map a build_canonical_questions result onto the aggregate phase."""
    state.phases["aggregate"] = PhaseState(
        status=PhaseStatus.done,
        counts={k: int(result.get(k, 0)) for k in (
            "questions", "provisional", "included_quantitative_claims",
            "included_narrative_claims", "excluded_claims")},
        last_run=now)
    state.lineage.append(LineageEvent(date=now, kind="aggregate", detail=json.dumps(result)))
    state.updated = now


def record_mismatch(state: ProjectState, result: dict, now: str) -> None:
    """Map a mismatch-map build result onto the mismatch phase."""
    state.phases["mismatch"] = PhaseState(
        status=PhaseStatus.done,
        counts={k: int(result.get(k, 0)) for k in (
            "pairs", "clusters", "conflicting_clusters", "eligible_questions",
            "excluded_questions", "comparable_pairs", "incomparable_pairs")},
        last_run=now)
    state.lineage.append(LineageEvent(date=now, kind="mismatch", detail=json.dumps(result)))
    state.updated = now


def record_vocab_promote(state: ProjectState, result: dict, now: str) -> None:
    """Map an apply_vocab_edits result onto the vocab_promote phase."""
    state.phases["vocab_promote"] = PhaseState(
        status=PhaseStatus.done,
        counts={k: int(result.get(k, 0) or 0) for k in
                ("promoted", "relabeled", "merged", "skipped", "impacted_claims")},
        last_run=now)
    state.lineage.append(LineageEvent(date=now, kind="vocab_promote",
                                      detail=json.dumps(
                                          {k: result.get(k) for k in
                                           ("promoted", "relabeled", "merged",
                                            "skipped", "impacted_claims")})))
    state.updated = now


def record_review(state: ProjectState, rollup: dict, now: str) -> None:
    """Map a reviews-import rollup onto the review phase."""
    state.phases["review"] = PhaseState(
        status=PhaseStatus.done,
        counts={k: rollup.get(k, 0) for k in
                ("approved", "rejected", "flagged", "corrected", "stale")},
        last_run=now)
    state.lineage.append(LineageEvent(date=now, kind="review", detail=json.dumps(rollup)))
    state.updated = now


def next_checkpoint_version(state: ProjectState, phase: str) -> int:
    """1-based, per-phase, monotonic version number for the next checkpoint."""
    existing = [c.version for c in state.checkpoints if c.phase == phase]
    return max(existing, default=0) + 1


def record_checkpoint(state: ProjectState, phase: str, config: dict, counts: dict,
                       now: str, note: str | None = None, version: int | None = None) -> Checkpoint:
    """Record that a store snapshot was taken for `phase`. Does not touch
    state.phases (the phase's own record_<phase> call already did that);
    this only logs the fact that a versioned snapshot now exists on disk.

    `version`, if given, is used as-is instead of being computed from the
    ledger alone -- callers pass state/checkpoint.py's next_safe_version()
    result here so a stale-ledger-after-restore can't collide with a
    checkpoint directory that already exists on disk (see its docstring)."""
    if version is None:
        version = next_checkpoint_version(state, phase)
    checkpoint = Checkpoint(phase=phase, version=version, timestamp=now,
                             config=dict(config), counts=dict(counts), note=note)
    state.checkpoints.append(checkpoint)
    if config.get("reason") != "pre-restore-safety-net":
        state.active_checkpoints[phase] = version
    state.lineage.append(LineageEvent(date=now, kind="checkpoint",
                                       detail=json.dumps({"phase": phase, "version": version})))
    state.updated = now
    return checkpoint


_NEXT_AFTER_EXTRACTION = {
    "find": "Run `find` using the protocol scope.",
    "fulltext": ("Some accepted studies have not been searched for full text. "
                 "Next, run `acquire-fulltext` (no model cost)."),
    "extract": ("Some studies have full text that has not been extracted: "
                "run `extract` with --dry-run to see the cost, then `extract`."),
    "fidelity": ("Findings are extracted. Next, check that every numeric result of the abstracts is "
                 "among them: run `completeness-check` with --dry-run to see the cost, then "
                 "`completeness-check`."),
    "code": ("Next, map the findings' populations, drugs and outcomes to standard terms: "
             "run `standardize-terms` with --dry-run to see the cost, then `standardize-terms`."),
    "label": ("Next, record each estimate's analysis type, adjustment and direction: "
              "run `classify-estimates` with --dry-run to see the cost, then "
              "`classify-estimates`."),
    "synthesize": "Next, run `group-by-question` (no cost).",
    "dashboard": "The findings are grouped by question. Run `dashboard` to see them.",
    None: ("Every step is up to date. Run `dashboard` to see the results, or `refresh` to look "
           "for new papers."),
}


def _after_extraction(state: ProjectState, store_dir) -> str:
    """The next step for a store whose extraction ran: the one the web app shows."""
    from pathlib import Path
    from living_evidence.tools.state.step_status import next_step, step_statuses
    statuses = step_statuses(Path(store_dir), state)
    key = next_step(Path(store_dir), state, statuses)
    if key is None and statuses["code"] == "waiting":
        return ("Extraction ran but the store holds no findings. Add full text "
                "(`acquire-fulltext`, or PDFs in fulltext/) and run `extract` again.")
    return _NEXT_AFTER_EXTRACTION[key]


def next_action(state: ProjectState, store_dir=None) -> str:
    """The single recommended next step, from the current ledger and, when the
    store's location is given, from what the store already holds."""
    if state.protocol is None:
        return "Define intent (Phase 0): set a protocol with `intent`."
    extracted = state.phases.get("extract")
    if store_dir is not None and extracted and extracted.status == PhaseStatus.done:
        return _after_extraction(state, store_dir)
    from living_evidence.tools.state.resume import imported_resume_action
    resume_action = imported_resume_action(state)
    if resume_action:
        return resume_action
    if state.phases["find"].status == PhaseStatus.pending:
        return "Run `find` using the protocol scope."
    if state.phases["extract"].status == PhaseStatus.blocked:
        return ("Review accepted (studies/), queued (_queue/), rejected (_rejected/); "
                "then run `extract` to build claims.")
    extract_ph = state.phases.get("extract")
    review_ph = state.phases.get("review")
    if extract_ph and extract_ph.status == PhaseStatus.done and (
            review_ph is None or review_ph.status != PhaseStatus.done):
        return ("Extract done. Run `review-ui`, open review-<slug>.html, mark claims "
                "against the evidence, then hand back the exported reviews file.")
    if review_ph and review_ph.status == PhaseStatus.done:
        return ("Review applied. Re-extract picks up new full text; your reviews "
                "re-attach automatically. Resolve any `stale` entries.")
    return ("Review extracted claims (claims/); download full text for any "
            "needs_fulltext studies and re-run `extract`.")
