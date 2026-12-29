"""Schema models for the living-evidence Markdown store.

Every extracted field is a Facet (label + code + quote + confidence).
A null field is a signal, not a failure. Judgment fields (rob_rating,
grade_certainty) are left None in v1 and flagged for human review.
"""
from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, computed_field, model_validator


class StudySystem(str, Enum):
    human = "human"
    in_vivo = "in-vivo"
    in_vitro = "in-vitro"
    in_silico = "in-silico"


class VenueType(str, Enum):
    peer_reviewed_journal = "peer-reviewed-journal"
    preprint = "preprint"
    conference_abstract = "conference-abstract"
    trial_registry = "trial-registry"
    secondary_reanalysis = "secondary-reanalysis"


class LifecycleStatus(str, Enum):
    found = "found"
    gated = "gated"
    classified = "classified"
    extracted = "extracted"
    superseded = "superseded"


class Facet(BaseModel):
    label: str
    code: str | None = None
    quote: str | None = None
    confidence: float | None = None
    level: str | None = None  # outcome only: "clinical" | "surrogate"
    code_list: list[str] = Field(default_factory=list)  # ICD/CPT/Read codes operationalizing the concept
    validation: str | None = None                       # algorithm validation / PPV (esp. outcome facet)
    is_primary: bool | None = None                      # outcome only: the study's primary outcome (CONSORT)


class Estimand(BaseModel):
    # ICH E9(R1) attributes: treatment, population (bound at Claim.population),
    # variable/endpoint, population-level summary, intercurrent-event strategy.
    treatment_strategy: str | None = None            # ICH attr 1: Treatment
    variable_endpoint: str | None = None             # ICH attr 3: Variable/endpoint
    population_summary_measure: str | None = None     # ICH attr 4: summary measure
    intercurrent_event_strategy: str | None = None    # ICH attr 5 (enum; validate-and-flag)
    intercurrent_events: list[str] = Field(default_factory=list)  # which ICEs the strategy covers
    # TTE constructs (NOT ICH attributes, kept): time-zero alignment + causal contrast.
    time_zero: str | None = None
    causal_contrast: str | None = None                # "ITT" | "per-protocol" (validate-and-flag)
    # Contrast/time attributes needed to distinguish estimates that share PICO.
    comparator_strategy: str | None = None
    time_frame: str | None = None
    outcome_measure: str | None = None
    analysis_population: str | None = None


class EstimateAttributes(BaseModel):
    """Analysis-specific identity below an estimand.

    Missing values are unknown, not an assertion that two estimates are
    equivalent. Text is retained until source arm/analysis IDs are verified.
    """
    analysis_id: str | None = None
    arm_ids: list[str] = Field(default_factory=list)
    shared_control_id: str | None = None
    comparison_direction: str | None = None
    analysis_population: str | None = None
    estimator: str | None = None
    time_frame: str | None = None
    outcome_measure: str | None = None


class DataAsset(BaseModel):
    relevance: str | None = None
    reliability: str | None = None
    source: str | None = None  # "claims" | "EHR" | ...
    linkage: str | None = None


class SourceDisagreement(BaseModel):
    """The paper prints two different numbers for one result: one in the prose,
    one in a table or figure. The prose number is the one to use; this keeps both
    so a later step can show the reader that the paper disagrees with itself."""
    text_value: str | None = None     # the numbers as the prose prints them
    other_value: str | None = None    # the numbers as the table or figure prints them
    other_source: str | None = None   # where the other numbers are, e.g. "Table 2"
    other_quote: str | None = None    # the span of the table or figure, as the model copied it
    noted_by: str | None = None       # "extractor" | "verifier"


class Finding(BaseModel):
    effect: str | None = None  # "HR" | "OR" | "RR"
    value: float | None = None
    ci: list[float] | None = None
    direction: str | None = None
    quote: str | None = None
    # Set only when the prose and a table or figure disagree on this result.
    source_disagreement: SourceDisagreement | None = None


class AbsoluteEffect(BaseModel):
    baseline_risk: float | None = None
    with_intervention: float | None = None
    risk_difference: float | None = None
    unit: str | None = None          # e.g. "per 1000"


class GradeDomain(BaseModel):
    level: str | None = None         # downgrade: none|serious|very_serious; upgrade: yes|None
    reason: str | None = None


class GradeAssessment(BaseModel):
    overall_certainty: str | None = None   # high|moderate|low|very_low
    risk_of_bias: GradeDomain | None = None
    inconsistency: GradeDomain | None = None
    indirectness: GradeDomain | None = None
    imprecision: GradeDomain | None = None
    publication_bias: GradeDomain | None = None
    large_effect: GradeDomain | None = None
    dose_response: GradeDomain | None = None
    plausible_confounding: GradeDomain | None = None
    relative_effect: "Finding | None" = None
    absolute_effect: AbsoluteEffect | None = None
    n_studies: int | None = None
    n_participants: int | None = None


class StudySystemDistance(BaseModel):
    khoury: str | None = None  # "T0".."T4"


class Mismatch(BaseModel):
    population: float | None = None
    intervention: float | None = None
    comparator: float | None = None
    outcome: float | None = None
    study_system: StudySystemDistance | None = None
    flags: list[str] = Field(default_factory=list)


class Provenance(BaseModel):
    fetched: str | None = None  # "full-text" | "abstract"
    retrieved_at: str | None = None
    retrieval_query: str | None = None
    retrieval_sources: list[str] = Field(default_factory=list)


class CountSet(BaseModel):
    n_exposed: int | None = None
    n_comparator: int | None = None
    n_events: int | None = None


class RWEMethods(BaseModel):
    data_source_name: str | None = None
    data_source_version: str | None = None
    data_source_region: str | None = None
    study_period: str | None = None
    comparator_type: str | None = None        # "active_comparator" | "non_user" | "other"
    design_features: list[str] = Field(default_factory=list)  # "new_user","active_comparator","SCCS",...
    exposure_window: str | None = None
    washout_window: str | None = None
    follow_up_start: str | None = None
    follow_up_exit: str | None = None
    confounders: list[str] = Field(default_factory=list)
    covariate_assessment_window: str | None = None
    confounding_adjustment_method: str | None = None   # PS matching/IPTW/g-methods/regression (also TTE)
    analytic_method: str | None = None
    missing_data_handling: str | None = None
    sensitivity_analyses: list[str] = Field(default_factory=list)
    subgroup_analyses: list[str] = Field(default_factory=list)
    negative_control_analyses: list[str] = Field(default_factory=list)  # TTE falsification
    counts: CountSet | None = None


class Verification(BaseModel):
    status: str | None = None        # verified|mismatch|unsupported|technical_failure|metadata statuses
    checked_id: str | None = None    # the identifier sent to the gate, e.g. "pmid:12345678"
    checked_at: str | None = None
    note: str | None = None
    backend: str | None = None
    model: str | None = None
    attempts: int | None = None
    failure_type: str | None = None
    cause: str | None = None         # supported|source_conflict|model_error|missing_supplement|...
    prompt_version: str | None = None
    input_reference: dict[str, Any] | None = None
    # Bounded diagnostic snippets only; never prompts, headers, or API keys.
    call_trace: list[dict[str, Any]] = Field(default_factory=list)


class Relevance(BaseModel):
    relevant: bool | None = None     # None = unjudged (judge unreachable -> fail-open kept)
    confidence: float | None = None
    reason: str | None = None
    judged_against: str | None = None  # the query/scope the judgment was made against
    study_class: str | None = None   # judge-assigned ontology class (Layer-2 backstop)
    study_design: str | None = None  # judge-assigned subcategory (optional)
    screened_at: str | None = None
    screening_method: str | None = None  # design_rule|judge|judge_unreachable|judge_class_rule|manual
    backend: str | None = None
    model: str | None = None
    prompt_version: str | None = None
    decision_trace: list[dict[str, Any]] = Field(default_factory=list)


class ClaimRelevance(BaseModel):
    """Claim-level scope decision, independent of study eligibility."""
    disposition: Literal["protocol_specific", "out_of_scope", "uncertain"] = "uncertain"
    reason: str | None = None
    judged_against: str | None = None
    method: str = "unjudged"  # extractor|human|legacy_migration|unjudged
    backend: str | None = None
    model: str | None = None
    prompt_version: str | None = None
    input_reference: dict[str, Any] | None = None
    decided_at: str | None = None
    human_adjudicated: bool = False
    decision_trace: list[dict[str, Any]] = Field(default_factory=list)


class ClaimContentAssessment(BaseModel):
    """Deterministic minimum-content and evidence-type assessment."""
    evidence_type: Literal["quantitative", "qualitative", "incomplete"] = "incomplete"
    disposition: Literal["complete", "insufficient_content"] = "insufficient_content"
    reasons: list[str] = Field(default_factory=list)
    rule_version: str = "claim-content-v1"


class ClaimRemediation(BaseModel):
    """Terminal handling of a pipeline-owned Claim defect.

    The original review reasons and verifier verdict remain on the Claim as an
    immutable audit trail.  This record states what the pipeline subsequently
    did with the defect so completed work does not remain in an active queue.
    """
    disposition: Literal[
        "repaired",
        "excluded_invalid_claim",
        "excluded_source_unavailable",
        "excluded_unsupported",
    ]
    reason: str
    policy_version: str = "claim-remediation-v1"
    resolved_at: str | None = None
    method: str | None = None
    prior_verification_status: str | None = None
    prior_verification_cause: str | None = None


class EvidenceSpan(BaseModel):
    """Exact, version-bound source location supporting one Claim field."""
    field: str
    quote: str
    chunk_id: str
    section: str | None = None
    document_sha256: str
    start_char: int | None = None
    end_char: int | None = None
    valid: bool = False


class AddedByHand(BaseModel):
    """A person added this finding because the extraction missed it. Its passage is the
    finding's quote, and its place in the source is in `evidence`."""
    at: str | None = None
    place: Literal["title", "abstract", "full text"]
    note: str | None = None


class SourceMember(BaseModel):
    source: str               # adapter the record came from: "pubmed" | "clinicaltrials"
    venue_type: str           # this manifestation's venue type (preprint vs journal vs registry)
    id: str                   # the adapter's native id for this manifestation
    date: str | None = None


class TrialRef(BaseModel):
    nct: str
    relation: Literal["declared_by_pub", "reports_results", "derived"]


class Trial(BaseModel):
    node_type: Literal["trial"] = "trial"
    trial_id: str                  # "t_" + NCT, e.g. "t_NCT04000001"
    nct: str
    title: str | None = None
    status: str | None = None      # CT.gov overallStatus, e.g. "COMPLETED"
    start_year: int | None = None
    studies: list[str] = Field(default_factory=list)       # study_ids reporting this trial
    result_pmids: list[str] = Field(default_factory=list)  # RESULT/DERIVED pmids from CT.gov


class Synthesis(BaseModel):
    n_studies: int | None = None
    n_participants: int | None = None
    databases: list[str] = Field(default_factory=list)   # MEDLINE, Embase, ...
    search_dates: str | None = None
    model: str | None = None             # "random_effects" | "fixed_effect"
    k_estimates: int | None = None
    heterogeneity_i2: float | None = None
    heterogeneity_tau2: float | None = None
    heterogeneity_q_p: float | None = None
    pub_bias_assessed: bool | None = None
    registration_id: str | None = None   # PROSPERO id


class QuestionKey(BaseModel):
    population: str | None = None
    intervention: str | None = None
    comparator: str | None = None
    outcome: str | None = None
    study_system: StudySystem


class Arm(BaseModel):
    label: str
    n_randomized: int | None = None
    n_analyzed: int | None = None


class RCTMethods(BaseModel):
    registration_id: str | None = None         # NCT/ISRCTN
    randomization_method: str | None = None
    allocation_concealment: str | None = None
    blinding: list[str] = Field(default_factory=list)   # participants/providers/assessors
    arms: list[Arm] = Field(default_factory=list)
    analysis_set: str | None = None            # ITT | mITT | per_protocol
    harms: list[str] = Field(default_factory=list)


class Transparency(BaseModel):
    funding: str | None = None
    conflicts: str | None = None
    code_availability: str | None = None
    protocol_url: str | None = None
    data_sharing: str | None = None


class HeadlineClaim(BaseModel):
    text: str                                   # the headline assertion (stated/paraphrased)
    effect: str | None = None                   # effect the headline names, if any
    direction: str | None = None                # direction as the headline frames it
    population: str | None = None
    outcome: str | None = None
    mapped_claim_ids: list[str] = Field(default_factory=list)  # full-text claims bearing on it
    kind: str = "result"                        # result|sample|other; only a result is judged
    main: bool = False                          # states the study's main result
    # supported|caveat_omitted|overclaim, or no finding backs it: not_extracted|words_only|
    # not_in_paper once looked for in the paper, unsupported while that is not settled
    verdict: str | None = None
    rationale: str | None = None
    paper_quote: str | None = None              # the passage of the paper that reports it
    paper_note: str | None = None               # what the look in the paper found


class HeadlineFidelity(BaseModel):
    verdict: str | None = None                  # study rollup; worst of headline_claims, or "unjudged"
    headline_claims: list[HeadlineClaim] = Field(default_factory=list)
    source: str = "title+abstract"
    fetched: str | None = None                  # provenance of compared claims: full-text|abstract|mixed|none
    judged_at: str | None = None
    note: str | None = None


# Reverse map: legacy flat study_type -> (study_class, study_design).
_LEGACY_TO_CLASS: dict[str, tuple[str, str | None]] = {
    "primary": ("observational", None),
    "case_report": ("observational", "case_report"),
    "synthesis": ("synthesis", None),
    "rct": ("interventional", "rct"),
    "narrative_review": ("synthesis", "narrative_review"),
    "editorial": ("non_research", None),
}


class Study(BaseModel):
    node_type: Literal["study"] = "study"
    study_id: str
    study_class: str | None = None   # ontology top class (observational/interventional/...)
    study_design: str | None = None  # subcategory where applicable (cohort/rct/case_report/...)
    design_code: str | None = None   # NCIT concept code for the resolved class/design
    pub_types: list[str] = Field(default_factory=list)  # raw PubMed PublicationType list
    study_system: StudySystem | None = None
    venue_type: VenueType
    peer_review_status: str | None = None
    report_completeness: float | None = None
    identifiers: dict[str, str] = Field(default_factory=dict)
    sources: list[SourceMember] = Field(default_factory=list)
    trials: list[TrialRef] = Field(default_factory=list)
    title: str | None = None
    year: int | None = None
    version: int = 1
    superseded_by: str | None = None
    extracted_schema_version: int | None = None        # SCHEMA_VERSION its claims were extracted under (P5)
    extraction_coverage: dict[str, Any] | None = None  # full-document chunk completion audit
    lifecycle_status: LifecycleStatus = LifecycleStatus.found
    verification: Verification | None = None
    relevance: Relevance | None = None
    screening_input: dict[str, Any] | None = None       # frozen protocol/query/title/abstract
    screening_input_sha256: str | None = None
    screening_run_id: str | None = None
    needs_review: bool = False                          # surfaced for human review
    review_reasons: list[str] = Field(default_factory=list)
    provenance: Provenance | None = None
    body: str | None = None                             # digest/abstract text
    claims: list[str] = Field(default_factory=list)
    synthesis: Synthesis | None = None                  # review-level metadata (synthesis tier)
    transparency: Transparency | None = None            # funding/conflicts/availability (cross-cutting)
    metadata_source_references: list[dict[str, Any]] = Field(default_factory=list)
    headline_fidelity: HeadlineFidelity | None = None   # A2: title/abstract vs full-text claims

    @model_validator(mode="before")
    @classmethod
    def _migrate_legacy_study_type(cls, values: dict) -> dict:
        """Migrate a legacy stored study_type into study_class/study_design when
        study_class is absent, then pop the study_type key (never stored).
        An explicit study_class always wins."""
        if not isinstance(values, dict):
            return values
        legacy = values.get("study_type")
        if legacy is not None and values.get("study_class") is None:
            sc, sd = _LEGACY_TO_CLASS.get(legacy, ("observational", None))
            values["study_class"] = sc
            if sd is not None:
                values.setdefault("study_design", sd)
        values.pop("study_type", None)
        return values

    @computed_field(exclude_if=lambda v: True)  # type: ignore[misc]
    @property
    def study_type(self) -> str | None:
        """Extractor tier token derived from study_class/study_design.
        Kept inline — do NOT import TIER_FOR from design.py (avoids schema→tools
        import); extractor + khoury + payload consumers unchanged.  None = unclassified."""
        c, d = self.study_class, self.study_design
        if c is None:
            return None
        if c == "interventional":
            return "rct"
        if c == "synthesis":
            return "synthesis"
        if c == "observational":
            return "case_report" if d == "case_report" else "primary"
        return "primary"  # preclinical_*/basic_invitro/non_research -> base prompt


class Claim(BaseModel):
    node_type: Literal["claim"] = "claim"
    claim_id: str
    # Claim remains the backward-compatible public name for the atomic
    # Estimate. It is never the outcome-population navigation family.
    claim_family_id: str | None = None
    estimand_id: str | None = None
    estimate_id: str | None = None
    hierarchy_schema_version: int = 2
    study_id: str
    frame: str  # "PICO" | "PICO+estimand" | "Preclinical PICO" | "ICO"
    intervention: Facet
    comparator: Facet | None = None
    outcome: Facet
    population: Facet
    estimand: Estimand | None = None
    estimate_attributes: EstimateAttributes = Field(default_factory=EstimateAttributes)
    rob_tool: str | None = None
    rob_rating: str | None = None       # JUDGMENT -> human queue in v1
    data_asset: DataAsset | None = None
    rwe: RWEMethods | None = None        # observational/RWE + TTE methods (primary tier)
    rct: RCTMethods | None = None        # RCT/CONSORT methods (rct tier)
    finding: Finding | None = None
    grade_certainty: str | None = None  # JUDGMENT -> human queue in v1
    grade: GradeAssessment | None = None   # structured GRADE; grade_certainty is derived from grade.overall_certainty
    answers: list[str] = Field(default_factory=list)
    mismatch: Mismatch | None = None
    needs_review: bool = False                          # extractor/judge flagged
    review_reasons: list[str] = Field(default_factory=list)
    provenance: Provenance | None = None                # fetched: full-text|abstract
    content_key: str | None = None       # stable identity for review-overlay binding
    review_keys: dict[str, str] = Field(default_factory=dict)  # family/estimand/estimate scopes
    extraction_check: Verification | None = None         # verified|mismatch|unsupported|technical_failure
    relevance: ClaimRelevance = Field(default_factory=ClaimRelevance)
    content_assessment: ClaimContentAssessment = Field(default_factory=ClaimContentAssessment)
    remediation: ClaimRemediation | None = None
    evidence: list[EvidenceSpan] = Field(default_factory=list)
    added_by_hand: AddedByHand | None = None             # None for every extracted finding
    codes: dict[str, str] = Field(default_factory=dict)   # non-facet field-path -> canonical code (Tier 2 mostly)
    proposal_refs: dict[str, str] = Field(default_factory=dict)  # field-path -> run proposal id
    code_status: str | None = None                        # "provisional" | "validated" (derived; rollup gating)
    outcome_components: list[str] = Field(default_factory=list)  # study-stated component codes of a composite outcome

    @model_validator(mode="before")
    @classmethod
    def _migrate_claim_policy(cls, values: dict) -> dict:
        """Legacy Claims must fail open to review, never silently enter synthesis."""
        if not isinstance(values, dict):
            return values
        values = dict(values)
        reasons = list(values.get("review_reasons") or [])
        if "relevance" not in values or values.get("relevance") is None:
            values["relevance"] = {
                "disposition": "uncertain",
                "reason": "legacy claim has no claim-level relevance decision",
                "method": "legacy_migration",
            }
            reasons.append("claim relevance: uncertain (legacy claim requires adjudication)")
        if "content_assessment" not in values or values.get("content_assessment") is None:
            values["content_assessment"] = {
                "evidence_type": "incomplete",
                "disposition": "insufficient_content",
                "reasons": ["legacy claim has not been assessed against minimum-content rules"],
                "rule_version": "claim-content-v1",
            }
            reasons.append("claim content: legacy claim requires assessment")
        values["review_reasons"] = sorted(set(reasons))
        if reasons:
            values["needs_review"] = True
        return values


class ClaimFamily(BaseModel):
    """Study-scoped outcome × population navigation group; never a result."""
    node_type: Literal["claim_family"] = "claim_family"
    claim_family_id: str
    study_id: str
    outcome: Facet
    population: Facet
    estimand_ids: list[str] = Field(default_factory=list)
    estimate_ids: list[str] = Field(default_factory=list)
    disposition_summary: dict[str, int] = Field(default_factory=dict)
    eligible_estimate_ids: list[str] = Field(default_factory=list)
    derivation: dict[str, Any] = Field(default_factory=dict)
    hierarchy_schema_version: int = 2


class EstimandNode(BaseModel):
    """Contrast-specific scientific question between a family and estimates."""
    node_type: Literal["estimand"] = "estimand"
    estimand_id: str
    claim_family_id: str
    study_id: str
    population: Facet
    intervention: Facet
    comparator: Facet | None = None
    outcome: Facet
    estimand: Estimand | None = None
    estimate_ids: list[str] = Field(default_factory=list)
    disposition_summary: dict[str, int] = Field(default_factory=dict)
    eligible_estimate_ids: list[str] = Field(default_factory=list)
    derivation: dict[str, Any] = Field(default_factory=dict)
    hierarchy_schema_version: int = 2


class CanonicalQuestion(BaseModel):
    node_type: Literal["canonical_question"] = "canonical_question"
    question_id: str
    key: QuestionKey
    label: str
    status: Literal["validated", "provisional"] = "provisional"
    # Code validation and question completeness are independent gates.
    code_validation_status: Literal["validated", "provisional"] | None = None
    completeness_status: Literal["complete", "incomplete"] = "incomplete"
    formal_synthesis_eligible: bool = False
    formal_synthesis_exclusions: list[str] = Field(default_factory=list)
    estimand_signature: str | None = None
    # Navigation stays PICO-grained; numeric consumers must operate within one
    # compatibility group and never pool across these keys.
    quantitative_groups: dict[str, list[str]] = Field(default_factory=dict)
    answered_by: list[str] = Field(default_factory=list)
    narrative_answered_by: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _migrate_canonical_gates(cls, values: dict) -> dict:
        """Derive explicit gates for legacy question nodes.

        Historical nodes used ``status`` for code validation and did not carry
        a separate completeness or formal-synthesis decision.
        """
        if not isinstance(values, dict):
            return values
        values = dict(values)
        status = values.get("code_validation_status") or values.get(
            "status") or "provisional"
        values.setdefault("code_validation_status", status)
        key = values.get("key") or {}

        def _axis(name: str):
            return key.get(name) if isinstance(key, dict) else getattr(key, name, None)

        missing = [name for name in ("population", "intervention", "comparator", "outcome")
                   if not _axis(name)]
        if missing:
            values["completeness_status"] = "incomplete"
        else:
            values.setdefault("completeness_status", "complete")
        exclusions = list(values.get("formal_synthesis_exclusions") or [])
        exclusions.extend(f"canonical:missing_{name}_code" for name in missing)
        if status != "validated":
            exclusions.append("canonical:provisional_code")
        exclusions = sorted(set(exclusions))
        values["formal_synthesis_exclusions"] = exclusions
        if exclusions:
            values["formal_synthesis_eligible"] = False
        else:
            values.setdefault("formal_synthesis_eligible", True)
        return values


NODE_MODELS = {
    "study": Study,
    "claim": Claim,
    "claim_family": ClaimFamily,
    "estimand": EstimandNode,
    "canonical_question": CanonicalQuestion,
    "trial": Trial,
}
