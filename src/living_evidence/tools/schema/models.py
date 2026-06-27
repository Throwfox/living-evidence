"""Schema models for the living-evidence Markdown store.

Every extracted field is a Facet (label + code + quote + confidence).
A null field is a signal, not a failure. Judgment fields (rob_rating,
grade_certainty) are left None in v1 and flagged for human review.
"""
from __future__ import annotations

from enum import Enum
from typing import Literal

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


class DataAsset(BaseModel):
    relevance: str | None = None
    reliability: str | None = None
    source: str | None = None  # "claims" | "EHR" | ...
    linkage: str | None = None


class Finding(BaseModel):
    effect: str | None = None  # "HR" | "OR" | "RR"
    value: float | None = None
    ci: list[float] | None = None
    direction: str | None = None
    quote: str | None = None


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
    status: str | None = None        # verified|preprint|metadata_mismatch|retracted|inferred|missing|unverified
    checked_id: str | None = None    # the identifier sent to the gate, e.g. "pmid:12345678"
    checked_at: str | None = None
    note: str | None = None


class Relevance(BaseModel):
    relevant: bool | None = None     # None = unjudged (judge unreachable -> fail-open kept)
    confidence: float | None = None
    reason: str | None = None
    judged_against: str | None = None  # the query/scope the judgment was made against
    study_class: str | None = None   # judge-assigned ontology class (Layer-2 backstop)
    study_design: str | None = None  # judge-assigned subcategory (optional)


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
    verdict: str | None = None                  # supported|overclaim|unsupported|caveat_omitted
    rationale: str | None = None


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
    lifecycle_status: LifecycleStatus = LifecycleStatus.found
    verification: Verification | None = None
    relevance: Relevance | None = None
    needs_review: bool = False                          # surfaced for human review
    review_reasons: list[str] = Field(default_factory=list)
    provenance: Provenance | None = None
    body: str | None = None                             # digest/abstract text
    claims: list[str] = Field(default_factory=list)
    synthesis: Synthesis | None = None                  # review-level metadata (synthesis tier)
    transparency: Transparency | None = None            # funding/conflicts/availability (cross-cutting)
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
    study_id: str
    frame: str  # "PICO" | "PICO+estimand" | "Preclinical PICO" | "ICO"
    intervention: Facet
    comparator: Facet | None = None
    outcome: Facet
    population: Facet
    estimand: Estimand | None = None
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
    extraction_check: Verification | None = None         # verifier verdict: verified|mismatch|unsupported|unverified
    codes: dict[str, str] = Field(default_factory=dict)   # non-facet field-path -> canonical code (Tier 2 mostly)
    code_status: str | None = None                        # "provisional" | "validated" (derived; rollup gating)
    outcome_components: list[str] = Field(default_factory=list)  # study-stated component codes of a composite outcome


class CanonicalQuestion(BaseModel):
    node_type: Literal["canonical_question"] = "canonical_question"
    question_id: str
    key: QuestionKey
    label: str
    status: Literal["validated", "provisional"] = "provisional"
    answered_by: list[str] = Field(default_factory=list)


NODE_MODELS = {
    "study": Study,
    "claim": Claim,
    "canonical_question": CanonicalQuestion,
    "trial": Trial,
}
