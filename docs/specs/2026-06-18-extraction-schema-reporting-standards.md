# Extraction-Schema Lit Review: Reporting Standards → Claim/Study Schema

> **Status (2026-06-18):** Lit review complete; schema delta **IMPLEMENTED — Tier 1 (`13b4a6a`) + Tier 2 (`cb0c211`) both SHIPPED.** This is the design artifact for roadmap item #7 ("extraction-schema lit review BEFORE broad runs"). Remaining = optional cross-cutting refinements only (see §4 + §6). Tier-by-tier shipped status in §4.

**Goal:** Survey the established reporting standards that govern the study designs this system ingests, derive the *union* of structured, machine-extractable fields each requires, reconcile that union against the current `Claim`/`Study` schema, and propose a study-type-aware schema delta that lets extraction be reporting-standard-compliant without bloating the lean common case.

**Why now:** The study-type-aware extractor (A, shipped) routes prompts/frames/RoB tools by `study_type`. Before running broad extraction over hundreds of studies, the *target field set* should be grounded in published standards, not improvised — otherwise we bake in an under-specified schema and re-extract later.

---

## 1. Standards surveyed (all citations gate-verified 2026-06-18)

Clustered by the `study_type` tier they govern. PMIDs ran through the repo's citation gate (`status: verified`, none retracted/preprint). ICH E9(R1) and ENCePP are regulatory/network documents with no PMID/DOI — cited by canonical URL.

### Observational / real-world-evidence (tier: `primary`, observational)
- [von Elm 2007 (PMID:17938396)](https://pubmed.ncbi.nlm.nih.gov/17938396/) — **STROBE**, generic observational reporting (22 items).
- [Benchimol 2015 (PMID:26440803)](https://pubmed.ncbi.nlm.nih.gov/26440803/) — **RECORD**, routinely-collected health data (extends STROBE; richest source of structured database fields).
- [Langan 2018 (PMID:30429167)](https://pubmed.ncbi.nlm.nih.gov/30429167/) — **RECORD-PE**, pharmacoepidemiology extension (drug-exposure granularity).
- [Wang 2021 (PMID:33436424)](https://pubmed.ncbi.nlm.nih.gov/33436424/) — **STaRT-RWE**, structured template; the closest 1:1 model for a structured store (Appendix Tables 3–9 are effectively the target field set).

### Causal inference / target-trial emulation (tier: `primary`, causal)
- ICH **E9(R1)** Estimands Addendum, Step 4 (2019) — [ICH database PDF](https://database.ich.org/sites/default/files/E9-R1_Step4_Guideline_2019_1203.pdf) (regulatory doc, no PMID).
- [Hernan 2016 (PMID:26994063)](https://pubmed.ncbi.nlm.nih.gov/26994063/) — **target trial emulation**, foundational.
- [Matthews 2022 (PMID:36041749)](https://pubmed.ncbi.nlm.nih.gov/36041749/) — TTE components (the 7-component target-trial protocol).
- [Cashin 2025 (PMID:40899949)](https://pubmed.ncbi.nlm.nih.gov/40899949/) — **TARGET statement**, 21-item TTE reporting checklist (JAMA 2025).
- [Hansford 2023 (PMID:37699620)](https://pubmed.ncbi.nlm.nih.gov/37699620/) — TARGET development protocol.
- ENCePP Guide on Methodological Standards in Pharmacoepidemiology, Rev. 11 (2023) — [ENCePP methodological guide](https://encepp.europa.eu/encepp-toolkit/methodological-guide_en) (network doc, no PMID).

### Randomized trials (tier: `primary`, RCT)
- [Schulz 2010 (PMID:20352064)](https://pubmed.ncbi.nlm.nih.gov/20352064/) — **CONSORT 2010** (canonical record; prefer over the journal reprints).
- [Hopewell 2025 (PMID:40228499)](https://pubmed.ncbi.nlm.nih.gov/40228499/) — **CONSORT 2025** (30 items; adds an open-science section).

### Evidence synthesis + certainty (tier: `synthesis`)
- [Page 2021 (PMID:33782057)](https://pubmed.ncbi.nlm.nih.gov/33782057/) — **PRISMA 2020** (canonical BMJ record).
- [Guyatt 2011 (PMID:21195583)](https://pubmed.ncbi.nlm.nih.gov/21195583/) — **GRADE guidelines 1** (evidence profiles + Summary-of-Findings tables).

---

## 2. Reconciliation against the current schema

The current `Claim` already encodes a forward-looking core: `finding` (effect/value/CI/direction) maps cleanly to every standard's result item; `estimand` partially reflects ICH E9(R1); `data_asset` (relevance/reliability/source/linkage) maps cleanly to ENCePP/RECORD data-source characterization; `rob_tool`/`rob_rating`/`grade_certainty` capture *appraisal output* (correctly distinct from the *methods* fields below).

Two gaps are **severe** (a whole study class or a whole standard cannot be represented); the rest are additive field gaps clustered by study type.

### 2a. SEVERE — GRADE certainty is a flat string
`Claim.grade_certainty: str` cannot represent the structure GRADE *is*: five downgrade domains (risk of bias, inconsistency, indirectness, imprecision, publication bias), three upgrade domains (large effect, dose-response, plausible confounding), the relative-vs-absolute effect pairing (the defining contribution of a Summary-of-Findings table), and the n-studies / n-participants behind each rating.

### 2b. SEVERE — synthesis studies have no home
Meta-analyses / systematic reviews (`study_type = synthesis`) have nowhere to store review-level metadata: pooled n (studies + participants), databases searched + dates, heterogeneity (I²/τ²/Q), synthesis model (random/fixed), k-estimates, subgroup/sensitivity analyses, publication-bias assessment, PROSPERO registration. A SoF table maps onto: one row = one outcome = one `Claim` + one GRADE assessment + the synthesis n-counts.

### 2c. Estimand is incomplete vs ICH E9(R1) (2 of 5 attributes)
Current `estimand = {intercurrent_event_strategy, time_zero, treatment_strategy, causal_contrast}`. Of ICH's 5 attributes it covers **Treatment** and **ICE strategy** only. Missing: **Variable/endpoint**, **Population-level summary measure**, and the **list of which intercurrent events** the strategy applies to. `time_zero` and `causal_contrast` are correct and useful but are **TTE constructs, not ICH estimand attributes** — keep, but they do not fill ICH attribute slots.

### 2d. RWE / pharmacoepi methods (highest field volume; STROBE+RECORD+RECORD-PE+STaRT-RWE)
No structured home for: data-source name/version/region, **code lists** (ICD/CPT/Read) per exposure/outcome/confounder facet, outcome **validation/PPV**, **confounders[]** + assessment window, **exposure/washout/follow-up windows**, **comparator type** (active-comparator vs non-user), analytic method, missing-data handling, sensitivity/subgroup analyses, **sample sizes** (n_exposed / n_comparator / n_events) + attrition, design features (new-user / active-comparator).

### 2e. TTE protocol (Hernán/Matthews/TARGET; overlaps 2d)
No home for: eligibility ruleset, assignment/emulation procedure, **confounding-adjustment method** (PS matching/weighting, IPTW, g-methods — distinct from the RoB *rating*), negative-control / falsification analyses (E-value), analysis plan.

### 2f. RCT/CONSORT
No home for: registration id, randomization method, allocation concealment, blinding, structured arms[] (n per arm), `outcome.is_primary`, analysis set (ITT/mITT/PP), structured harms[], absolute effect.

### 2g. Transparency (cross-cutting, STROBE 22 / CONSORT 25 / RECORD 22.1)
No home for: funding/conflicts, code/protocol/data availability.

---

## 3. Proposed schema delta (study-type-aware, optional sub-models)

**Design principle:** the union is large, but no single study needs all of it. Mirror the existing optional-sub-model pattern (`estimand`, `data_asset`, `finding`, `mismatch` are already `| None`): add focused optional blocks that the **study-type-aware extractor populates conditionally**, leaving `Claim` lean for the common case. A `synthesis`-tier study fills `grade` + `synthesis`; an observational `primary` fills `rwe`; an RCT fills `rct`; all may fill the extended `estimand`. No flat-field bloat.

### 3a. Replace `grade_certainty: str` with a structured block (keep string as derived)
```
class GradeDomain(BaseModel):
    level: str | None = None      # "none" | "serious" | "very_serious" (downgrade); "yes"/None (upgrade)
    reason: str | None = None

class GradeAssessment(BaseModel):
    overall_certainty: str | None = None     # high | moderate | low | very_low
    risk_of_bias: GradeDomain | None = None
    inconsistency: GradeDomain | None = None
    indirectness: GradeDomain | None = None
    imprecision: GradeDomain | None = None
    publication_bias: GradeDomain | None = None
    large_effect: GradeDomain | None = None
    dose_response: GradeDomain | None = None
    plausible_confounding: GradeDomain | None = None
    relative_effect: Finding | None = None    # reuse Finding
    absolute_effect: AbsoluteEffect | None = None
    n_studies: int | None = None
    n_participants: int | None = None

class AbsoluteEffect(BaseModel):
    baseline_risk: float | None = None
    with_intervention: float | None = None
    risk_difference: float | None = None
    unit: str | None = None          # e.g. "per 1000"

# Claim.grade: GradeAssessment | None = None
# Claim.grade_certainty kept as a denormalized convenience string (derived from grade.overall_certainty)
```

### 3b. Add a `Synthesis` block (synthesis-tier; on Study, with per-outcome GRADE on the Claim)
```
class Synthesis(BaseModel):
    n_studies: int | None = None
    n_participants: int | None = None
    databases: list[str] = []         # MEDLINE, Embase, ...
    search_dates: str | None = None
    model: str | None = None          # "random_effects" | "fixed_effect"
    k_estimates: int | None = None
    heterogeneity_i2: float | None = None
    heterogeneity_tau2: float | None = None
    heterogeneity_q_p: float | None = None
    pub_bias_assessed: bool | None = None
    registration_id: str | None = None   # PROSPERO
# Study.synthesis: Synthesis | None = None
```

### 3c. Extend `Estimand` to full ICH E9(R1)
```
# add to Estimand:
variable_endpoint: str | None = None          # ICH attribute 3
population_summary_measure: str | None = None  # ICH attribute 4 (defined contrast statistic)
intercurrent_events: list[str] = []           # which ICEs the strategy applies to
# enum-constrain (validate, don't hard-fail): intercurrent_event_strategy ∈
#   {treatment_policy, composite, hypothetical, principal_stratum, while_on_treatment}
#   causal_contrast ∈ {ITT, per_protocol}
```

### 3d. Add an `RWEMethods` block (observational primary; covers STROBE/RECORD/RECORD-PE/STaRT-RWE/ENCePP)
```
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
    design_features: list[str] = []           # "new_user", "active_comparator", "SCCS", ...
    exposure_window: str | None = None
    washout_window: str | None = None
    follow_up_start: str | None = None
    follow_up_exit: str | None = None
    confounders: list[str] = []
    covariate_assessment_window: str | None = None
    confounding_adjustment_method: str | None = None  # PS matching/IPTW/g-methods/regression
    analytic_method: str | None = None
    missing_data_handling: str | None = None
    sensitivity_analyses: list[str] = []
    subgroup_analyses: list[str] = []
    negative_control_analyses: list[str] = []
    counts: CountSet | None = None
# Claim.rwe: RWEMethods | None = None
```

### 3e. Per-`Facet` additions (code lists + validation; STROBE 7 / RECORD 7.1 / STaRT-RWE)
```
# add to Facet:
code_list: list[str] = []        # ICD/CPT/Read codes operationalizing the concept
validation: str | None = None    # algorithm validation / PPV statement (esp. outcome facet)
```

### 3f. Add an `RCTMethods` block (CONSORT)
```
class Arm(BaseModel):
    label: str
    n_randomized: int | None = None
    n_analyzed: int | None = None

class RCTMethods(BaseModel):
    registration_id: str | None = None       # NCT/ISRCTN
    randomization_method: str | None = None
    allocation_concealment: str | None = None
    blinding: list[str] = []                  # participants/providers/assessors
    arms: list[Arm] = []
    analysis_set: str | None = None           # ITT | mITT | per_protocol
    harms: list[str] = []
# Claim.rct: RCTMethods | None = None
# Claim.outcome gains is_primary: bool | None via Facet (or a Claim-level flag)
```

### 3g. Add a transparency block (cross-cutting; on Study)
```
class Transparency(BaseModel):
    funding: str | None = None
    conflicts: str | None = None
    code_availability: str | None = None
    protocol_url: str | None = None
    data_sharing: str | None = None
# Study.transparency: Transparency | None = None
```

---

## 4. Build tiering (YAGNI — match the GLP-1/cancer corpus)

The live corpus is dominated by observational RWE + some RCTs + meta-analyses. Proposed order:

- **Tier 1 (build first):** 3a `GradeAssessment`, 3b `Synthesis`, 3c estimand→5 attributes, 3d `RWEMethods`, 3e per-Facet code_list/validation. These cover the two severe gaps + the highest-volume RWE gaps that the GLP-1/cancer corpus actually exercises.
- **Tier 2 (SHIPPED `cb0c211`):** 3f `RCTMethods` (+`Arm`, `Claim.rct`, `Facet.is_primary`, rct extractor tier block), 3g `Transparency` (`Study.transparency`, cross-cutting extractor block, `build_transparency` persisted in extract_run). Real but lower-frequency in this corpus. (RCT studies are excluded under default `rwd` focus, so `rct` populates only under `--focus all`; `transparency`+`is_primary` populate for all tiers.)

Each tier is a TDD slice: schema model + extractor prompt block (study-type-gated) + verifier coverage + back-compat (legacy `grade_certainty` string preserved as derived).

---

## 5. Back-compatibility & migration

- All new fields are optional sub-models defaulting to `None`/empty — existing `.json` nodes load unchanged (pydantic ignores absent optional fields).
- `grade_certainty` stays as a denormalized string so existing reads/overlay/UI keep working; new `grade` block is the structured source of truth, string derived from `grade.overall_certainty`.
- Enum constraints on estimand fields validate-and-warn (set `needs_review`) rather than hard-fail, to avoid dropping a claim on an unrecognized vocabulary value.
- No re-extraction required by the schema change itself; re-extraction populates the new fields opportunistically (the overlay re-attaches by content_key).

---

## 6. Open questions for the user

1. **Tier 1 scope OK, or fold RCTMethods in too?** The corpus has RCTs (e.g., the tirzepatide trials behind the meta-analysis), so 3f might be worth Tier 1.
2. **`Synthesis` on `Study` vs `Claim`?** Proposed on Study (review-level metadata is per-paper); per-outcome GRADE stays on the Claim. Confirm.
3. **How hard to enum-constrain estimand vocab** — validate-and-flag (proposed) vs hard reject vs free-text-only.
4. **TTE-specific block (3e in causal cluster) — separate `TTEProtocol` or fold eligibility/assignment/neg-controls into `RWEMethods`?** Proposed: fold into RWEMethods (most TTE studies are RWE), with `confounding_adjustment_method` + `negative_control_analyses` already there.
</content>
</invoke>
