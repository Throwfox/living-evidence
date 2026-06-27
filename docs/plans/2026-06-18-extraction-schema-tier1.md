# Extraction-Schema Tier 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Expand the living-evidence extraction schema to be reporting-standard-compliant (GRADE / PRISMA / ICH E9(R1) / STROBE-RECORD-RECORD-PE-STaRT-RWE / TTE) by adding study-type-aware **optional** sub-models, populated conditionally by the extractor, with the lean common case unchanged.

**Architecture:** Mirror the existing optional-sub-model pattern (`estimand`/`data_asset`/`finding`/`mismatch` are already `| None`). Add `GradeAssessment` (on Claim, replaces the flat `grade_certainty` string which becomes a derived convenience field), `Synthesis` (on Study), an extended `Estimand` (5 ICH attributes + validate-and-flag enums), `RWEMethods` (on Claim, folds TTE), and per-`Facet` `code_list`/`validation`. The `agent/` extractor emits the new keys; `tools/extract/claims.py` maps them; `dual_extractor` is already field-agnostic so it needs no change. All new fields default to `None`/empty → existing JSON nodes load unchanged.

**Tech Stack:** Python 3, pydantic v2, pytest. Repo `~/workspace/living-evidence`, venv at `.venv`. Run tests with `.venv/bin/python -m pytest`. Baseline: 249 tests green, tip `8956f79`. Spec: `docs/specs/2026-06-18-extraction-schema-reporting-standards.md`. Workflow: solo commits directly to master.

**Out of scope (Tier 2):** `RCTMethods`, `Transparency`. Do not build these.

---

### Task 1: GradeAssessment + AbsoluteEffect models; Claim.grade field; grade_certainty becomes derived

**Files:**
- Modify: `src/living_evidence/tools/schema/models.py`
- Test: `tests/test_schema_grade.py` (create)

- [ ] **Step 1: Write the failing test**

Create `tests/test_schema_grade.py`:

```python
from living_evidence.tools.schema.models import (
    Claim, Facet, GradeAssessment, GradeDomain, AbsoluteEffect, Finding,
)


def test_grade_assessment_holds_domains_and_effects():
    g = GradeAssessment(
        overall_certainty="moderate",
        risk_of_bias=GradeDomain(level="serious", reason="unblinded outcome"),
        imprecision=GradeDomain(level="none"),
        large_effect=GradeDomain(level="yes"),
        relative_effect=Finding(effect="HR", value=0.78, ci=[0.65, 0.94]),
        absolute_effect=AbsoluteEffect(baseline_risk=120.0, with_intervention=94.0,
                                       risk_difference=-26.0, unit="per 1000"),
        n_studies=7, n_participants=58000,
    )
    assert g.overall_certainty == "moderate"
    assert g.risk_of_bias.reason == "unblinded outcome"
    assert g.relative_effect.value == 0.78
    assert g.absolute_effect.risk_difference == -26.0
    assert g.n_studies == 7


def test_claim_accepts_structured_grade_and_keeps_certainty_string():
    c = Claim(claim_id="c_x", study_id="s_x", frame="PICO",
              intervention=Facet(label="GLP-1 RA"), outcome=Facet(label="CRC"),
              population=Facet(label="T2D"),
              grade=GradeAssessment(overall_certainty="low"),
              grade_certainty="low")
    assert c.grade.overall_certainty == "low"
    assert c.grade_certainty == "low"


def test_claim_grade_defaults_none_backcompat():
    c = Claim(claim_id="c_x", study_id="s_x", frame="PICO",
              intervention=Facet(label="i"), outcome=Facet(label="o"),
              population=Facet(label="p"))
    assert c.grade is None
    assert c.grade_certainty is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_schema_grade.py -v`
Expected: FAIL with `ImportError: cannot import name 'GradeAssessment'`.

- [ ] **Step 3: Add the models**

In `src/living_evidence/tools/schema/models.py`, after the `Finding` class (around line 66), add:

```python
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
```

In the `Claim` class, add a new field directly below the existing `grade_certainty` line (currently line 171, `grade_certainty: str | None = None  # JUDGMENT -> human queue in v1`):

```python
    grade: GradeAssessment | None = None   # structured GRADE; grade_certainty is derived from grade.overall_certainty
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_schema_grade.py -v`
Expected: PASS (3 passed).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/schema/models.py tests/test_schema_grade.py
git commit -m "feat(schema): structured GradeAssessment on Claim (grade_certainty now derived)"
```

---

### Task 2: Synthesis model on Study

**Files:**
- Modify: `src/living_evidence/tools/schema/models.py`
- Test: `tests/test_schema_synthesis.py` (create)

- [ ] **Step 1: Write the failing test**

Create `tests/test_schema_synthesis.py`:

```python
from living_evidence.tools.schema.models import Study, Synthesis, VenueType


def test_synthesis_holds_review_level_metadata():
    syn = Synthesis(n_studies=12, n_participants=340000,
                    databases=["MEDLINE", "Embase"], search_dates="inception-2024",
                    model="random_effects", k_estimates=12,
                    heterogeneity_i2=43.0, heterogeneity_tau2=0.02,
                    heterogeneity_q_p=0.07, pub_bias_assessed=True,
                    registration_id="CRD42024000001")
    assert syn.n_studies == 12
    assert syn.databases == ["MEDLINE", "Embase"]
    assert syn.heterogeneity_i2 == 43.0
    assert syn.registration_id == "CRD42024000001"


def test_study_synthesis_optional_defaults_none():
    s = Study(study_id="s_x", venue_type=VenueType.peer_reviewed_journal)
    assert s.synthesis is None
    s2 = Study(study_id="s_y", venue_type=VenueType.peer_reviewed_journal,
               synthesis=Synthesis(n_studies=5))
    assert s2.synthesis.n_studies == 5
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_schema_synthesis.py -v`
Expected: FAIL with `ImportError: cannot import name 'Synthesis'`.

- [ ] **Step 3: Add the model + Study field**

In `src/living_evidence/tools/schema/models.py`, add (before the `Study` class, after `Trial`, around line 121):

```python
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
```

In the `Study` class, add below the `claims: list[str]` line (currently line 154):

```python
    synthesis: Synthesis | None = None                  # review-level metadata (synthesis tier)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_schema_synthesis.py -v`
Expected: PASS (2 passed).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/schema/models.py tests/test_schema_synthesis.py
git commit -m "feat(schema): Synthesis review-level metadata block on Study"
```

---

### Task 3: Extend Estimand to 5 ICH E9(R1) attributes

**Files:**
- Modify: `src/living_evidence/tools/schema/models.py`
- Test: `tests/test_schema_estimand.py` (create)

- [ ] **Step 1: Write the failing test**

Create `tests/test_schema_estimand.py`:

```python
from living_evidence.tools.schema.models import Estimand


def test_estimand_has_five_ich_attributes():
    e = Estimand(treatment_strategy="semaglutide 1mg weekly",
                 variable_endpoint="incident colorectal cancer at 5y",
                 population_summary_measure="hazard ratio",
                 intercurrent_event_strategy="treatment_policy",
                 intercurrent_events=["discontinuation", "rescue medication"],
                 time_zero="first prescription", causal_contrast="ITT")
    assert e.variable_endpoint == "incident colorectal cancer at 5y"
    assert e.population_summary_measure == "hazard ratio"
    assert e.intercurrent_events == ["discontinuation", "rescue medication"]


def test_estimand_legacy_fields_still_default_none():
    e = Estimand()
    assert e.variable_endpoint is None
    assert e.population_summary_measure is None
    assert e.intercurrent_events == []
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_schema_estimand.py -v`
Expected: FAIL with `TypeError`/validation error on `variable_endpoint`.

- [ ] **Step 3: Extend the model**

In `src/living_evidence/tools/schema/models.py`, replace the `Estimand` class (currently lines 46-50) with:

```python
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_schema_estimand.py -v`
Expected: PASS (2 passed).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/schema/models.py tests/test_schema_estimand.py
git commit -m "feat(schema): extend Estimand to full ICH E9(R1) 5-attribute set"
```

---

### Task 4: Per-Facet code_list + validation

**Files:**
- Modify: `src/living_evidence/tools/schema/models.py`
- Test: `tests/test_schema_facet.py` (create)

- [ ] **Step 1: Write the failing test**

Create `tests/test_schema_facet.py`:

```python
from living_evidence.tools.schema.models import Facet


def test_facet_code_list_and_validation():
    f = Facet(label="colorectal cancer",
              code_list=["ICD-10:C18", "ICD-10:C19", "ICD-10:C20"],
              validation="PPV 0.93 vs chart review")
    assert f.code_list == ["ICD-10:C18", "ICD-10:C19", "ICD-10:C20"]
    assert f.validation == "PPV 0.93 vs chart review"


def test_facet_new_fields_default_empty():
    f = Facet(label="x")
    assert f.code_list == []
    assert f.validation is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_schema_facet.py -v`
Expected: FAIL (validation error on `code_list`).

- [ ] **Step 3: Extend the Facet model**

In `src/living_evidence/tools/schema/models.py`, replace the `Facet` class (currently lines 38-43) with:

```python
class Facet(BaseModel):
    label: str
    code: str | None = None
    quote: str | None = None
    confidence: float | None = None
    level: str | None = None  # outcome only: "clinical" | "surrogate"
    code_list: list[str] = Field(default_factory=list)  # ICD/CPT/Read codes operationalizing the concept
    validation: str | None = None                       # algorithm validation / PPV (esp. outcome facet)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_schema_facet.py -v`
Expected: PASS (2 passed).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/schema/models.py tests/test_schema_facet.py
git commit -m "feat(schema): per-Facet code_list + validation fields"
```

---

### Task 5: RWEMethods + CountSet models on Claim

**Files:**
- Modify: `src/living_evidence/tools/schema/models.py`
- Test: `tests/test_schema_rwe.py` (create)

- [ ] **Step 1: Write the failing test**

Create `tests/test_schema_rwe.py`:

```python
from living_evidence.tools.schema.models import (
    Claim, Facet, RWEMethods, CountSet,
)


def test_rwe_methods_holds_design_and_counts():
    r = RWEMethods(
        data_source_name="Optum Clinformatics",
        data_source_version="2023Q4", data_source_region="US",
        study_period="2013-2022",
        comparator_type="active_comparator",
        design_features=["new_user", "active_comparator"],
        exposure_window="90d", washout_window="365d",
        follow_up_start="index+1d", follow_up_exit="event|disenroll|death",
        confounders=["age", "sex", "HbA1c", "BMI"],
        covariate_assessment_window="365d pre-index",
        confounding_adjustment_method="PS overlap weighting",
        analytic_method="Cox proportional hazards",
        missing_data_handling="complete case",
        sensitivity_analyses=["E-value", "alt exposure window"],
        subgroup_analyses=["by baseline BMI"],
        negative_control_analyses=["negative-control outcome: appendicitis"],
        counts=CountSet(n_exposed=12000, n_comparator=12000, n_events=310),
    )
    assert r.comparator_type == "active_comparator"
    assert r.confounding_adjustment_method == "PS overlap weighting"
    assert r.counts.n_events == 310
    assert "E-value" in r.sensitivity_analyses


def test_claim_rwe_optional_defaults_none():
    c = Claim(claim_id="c_x", study_id="s_x", frame="PICO",
              intervention=Facet(label="i"), outcome=Facet(label="o"),
              population=Facet(label="p"))
    assert c.rwe is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_schema_rwe.py -v`
Expected: FAIL with `ImportError: cannot import name 'RWEMethods'`.

- [ ] **Step 3: Add the models + Claim field**

In `src/living_evidence/tools/schema/models.py`, add before the `Claim` class (after `CanonicalQuestion` is fine too, but keep it above `Claim`; place right after the `Provenance` class, around line 83):

```python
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
```

In the `Claim` class, add below the `data_asset` line (currently line 169):

```python
    rwe: RWEMethods | None = None        # observational/RWE + TTE methods (primary tier)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_schema_rwe.py -v`
Expected: PASS (2 passed).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/schema/models.py tests/test_schema_rwe.py
git commit -m "feat(schema): RWEMethods + CountSet block on Claim (folds TTE)"
```

---

### Task 6: claims.py — map new draft fields onto Claim (grade, rwe, extended estimand, facet extras) + enum validate-and-flag

**Files:**
- Modify: `src/living_evidence/tools/extract/claims.py`
- Test: `tests/test_extract_claims_tier1.py` (create)

- [ ] **Step 1: Write the failing test**

Create `tests/test_extract_claims_tier1.py`:

```python
from living_evidence.tools.extract.claims import build_claims


def _base_draft(**extra):
    d = {
        "outcome": {"label": "colorectal cancer", "quote": "CRC", "confidence": 0.9},
        "population": {"label": "T2D", "quote": "type 2 diabetes", "confidence": 0.9},
        "intervention": {"label": "GLP-1 RA", "quote": "GLP-1", "confidence": 0.9},
    }
    d.update(extra)
    return d


def test_grade_mapped_and_certainty_derived():
    draft = _base_draft(grade={
        "overall_certainty": "moderate",
        "risk_of_bias": {"level": "serious", "reason": "unblinded"},
        "n_studies": 7, "n_participants": 58000,
        "relative_effect": {"effect": "HR", "value": 0.78, "ci": [0.65, 0.94]},
        "absolute_effect": {"baseline_risk": 120, "with_intervention": 94,
                            "risk_difference": -26, "unit": "per 1000"},
    })
    [c] = build_claims("s_1", [draft], study_type="synthesis")
    assert c.grade.overall_certainty == "moderate"
    assert c.grade.risk_of_bias.reason == "unblinded"
    assert c.grade.relative_effect.value == 0.78
    assert c.grade.absolute_effect.risk_difference == -26.0
    assert c.grade_certainty == "moderate"   # derived from grade.overall_certainty


def test_facet_code_list_and_validation_mapped():
    draft = _base_draft()
    draft["outcome"]["code_list"] = ["ICD-10:C18", "ICD-10:C19"]
    draft["outcome"]["validation"] = "PPV 0.93"
    [c] = build_claims("s_1", [draft], study_type="primary")
    assert c.outcome.code_list == ["ICD-10:C18", "ICD-10:C19"]
    assert c.outcome.validation == "PPV 0.93"


def test_rwe_block_mapped():
    draft = _base_draft(rwe={
        "data_source_name": "Optum", "comparator_type": "active_comparator",
        "confounding_adjustment_method": "PS weighting",
        "confounders": ["age", "sex"],
        "counts": {"n_exposed": 100, "n_comparator": 100, "n_events": 10},
        "negative_control_analyses": ["neg-control outcome"],
    })
    [c] = build_claims("s_1", [draft], study_type="primary")
    assert c.rwe.data_source_name == "Optum"
    assert c.rwe.counts.n_events == 10
    assert c.rwe.confounders == ["age", "sex"]


def test_estimand_five_attributes_mapped():
    draft = _base_draft(estimand={
        "treatment_strategy": "sema 1mg", "variable_endpoint": "incident CRC 5y",
        "population_summary_measure": "hazard ratio",
        "intercurrent_event_strategy": "treatment_policy",
        "intercurrent_events": ["discontinuation"],
        "time_zero": "first rx", "causal_contrast": "ITT"})
    [c] = build_claims("s_1", [draft], study_type="primary")
    assert c.estimand.variable_endpoint == "incident CRC 5y"
    assert c.estimand.intercurrent_events == ["discontinuation"]
    assert not c.needs_review   # all enum values valid


def test_invalid_estimand_enum_flags_review_but_keeps_value():
    draft = _base_draft(estimand={"intercurrent_event_strategy": "made_up_strategy",
                                  "causal_contrast": "as-treated"})
    [c] = build_claims("s_1", [draft], study_type="primary")
    assert c.estimand.intercurrent_event_strategy == "made_up_strategy"  # value kept
    assert c.needs_review
    assert any("intercurrent_event_strategy" in r for r in c.review_reasons)
    assert any("causal_contrast" in r for r in c.review_reasons)


def test_no_new_fields_is_backward_compatible():
    [c] = build_claims("s_1", [_base_draft()], study_type="primary")
    assert c.grade is None and c.rwe is None
    assert not c.needs_review
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_extract_claims_tier1.py -v`
Expected: FAIL (`c.grade` AttributeError on the built claim is impossible since field exists, but mapping not done → `c.grade is None` when grade supplied → assertion fails on `test_grade_mapped...`).

- [ ] **Step 3: Implement the mapping**

In `src/living_evidence/tools/extract/claims.py`:

Update the imports block (currently lines 15-18) to:

```python
from living_evidence.tools.review.identity import claim_content_key
from living_evidence.tools.schema.models import (
    AbsoluteEffect, Claim, CountSet, DataAsset, Estimand, Facet, Finding,
    GradeAssessment, GradeDomain, Provenance, RWEMethods,
)
```

Replace `_facet` (lines 25-32) with (adds code_list + validation):

```python
def _facet(d: Any) -> Facet | None:
    if not isinstance(d, dict):
        return None
    label = d.get("label")
    if not label:
        return None
    code_list = d.get("code_list")
    code_list = [str(x) for x in code_list] if isinstance(code_list, (list, tuple)) else []
    return Facet(label=str(label), code=d.get("code"), quote=d.get("quote"),
                 confidence=d.get("confidence"), level=d.get("level"),
                 code_list=code_list, validation=d.get("validation"))
```

Replace `_estimand` (lines 48-54) with the 5-attribute mapper:

```python
def _estimand(d: Any) -> Estimand | None:
    keys = ("time_zero", "treatment_strategy", "causal_contrast",
            "intercurrent_event_strategy", "variable_endpoint",
            "population_summary_measure", "intercurrent_events")
    if not isinstance(d, dict) or not any(d.get(k) for k in keys):
        return None
    ice = d.get("intercurrent_events")
    ice = [str(x) for x in ice] if isinstance(ice, (list, tuple)) else []
    return Estimand(
        treatment_strategy=d.get("treatment_strategy"),
        variable_endpoint=d.get("variable_endpoint"),
        population_summary_measure=d.get("population_summary_measure"),
        intercurrent_event_strategy=d.get("intercurrent_event_strategy"),
        intercurrent_events=ice,
        time_zero=d.get("time_zero"),
        causal_contrast=d.get("causal_contrast"))
```

Add, right after `_estimand`, the enum vocab + validator and the grade/rwe builders:

```python
# ICH E9(R1) intercurrent-event strategies; CONSORT/ICH analysis-set contrasts.
# Validate-and-flag: an out-of-vocab value is KEPT but flags the claim for review
# (never hard-rejected -- a novel vocabulary term should not drop a claim).
_ICE_STRATEGIES = {"treatment_policy", "composite", "hypothetical",
                   "principal_stratum", "while_on_treatment"}
_CAUSAL_CONTRASTS = {"itt", "per-protocol", "per_protocol", "modified-itt", "mitt"}


def _estimand_enum_reasons(e: Estimand | None) -> list[str]:
    if e is None:
        return []
    out = []
    s = e.intercurrent_event_strategy
    if s and s.lower() not in _ICE_STRATEGIES:
        out.append(f"non-standard intercurrent_event_strategy: {s}")
    c = e.causal_contrast
    if c and c.lower() not in _CAUSAL_CONTRASTS:
        out.append(f"non-standard causal_contrast: {c}")
    return out


def _grade_domain(d: Any) -> GradeDomain | None:
    if not isinstance(d, dict) or not any(d.get(k) for k in ("level", "reason")):
        return None
    return GradeDomain(level=d.get("level"), reason=d.get("reason"))


def _grade(d: Any) -> GradeAssessment | None:
    if not isinstance(d, dict):
        return None
    abs_d = d.get("absolute_effect")
    abs_eff = None
    if isinstance(abs_d, dict):
        def _f(k):
            v = abs_d.get(k)
            return float(v) if isinstance(v, (int, float)) else None
        abs_eff = AbsoluteEffect(baseline_risk=_f("baseline_risk"),
                                 with_intervention=_f("with_intervention"),
                                 risk_difference=_f("risk_difference"),
                                 unit=abs_d.get("unit"))
    g = GradeAssessment(
        overall_certainty=d.get("overall_certainty"),
        risk_of_bias=_grade_domain(d.get("risk_of_bias")),
        inconsistency=_grade_domain(d.get("inconsistency")),
        indirectness=_grade_domain(d.get("indirectness")),
        imprecision=_grade_domain(d.get("imprecision")),
        publication_bias=_grade_domain(d.get("publication_bias")),
        large_effect=_grade_domain(d.get("large_effect")),
        dose_response=_grade_domain(d.get("dose_response")),
        plausible_confounding=_grade_domain(d.get("plausible_confounding")),
        relative_effect=_finding(d.get("relative_effect")),
        absolute_effect=abs_eff,
        n_studies=d.get("n_studies") if isinstance(d.get("n_studies"), int) else None,
        n_participants=d.get("n_participants") if isinstance(d.get("n_participants"), int) else None,
    )
    # Empty object (all-None) -> treat as absent.
    if not g.model_dump(exclude_none=True, exclude_defaults=True):
        return None
    return g


def _count_set(d: Any) -> CountSet | None:
    if not isinstance(d, dict):
        return None
    def _i(k):
        v = d.get(k)
        return int(v) if isinstance(v, int) else None
    cs = CountSet(n_exposed=_i("n_exposed"), n_comparator=_i("n_comparator"),
                  n_events=_i("n_events"))
    return cs if cs.model_dump(exclude_none=True) else None


def _str_list(v: Any) -> list[str]:
    return [str(x) for x in v] if isinstance(v, (list, tuple)) else []


def _rwe(d: Any) -> RWEMethods | None:
    if not isinstance(d, dict):
        return None
    r = RWEMethods(
        data_source_name=d.get("data_source_name"),
        data_source_version=d.get("data_source_version"),
        data_source_region=d.get("data_source_region"),
        study_period=d.get("study_period"),
        comparator_type=d.get("comparator_type"),
        design_features=_str_list(d.get("design_features")),
        exposure_window=d.get("exposure_window"),
        washout_window=d.get("washout_window"),
        follow_up_start=d.get("follow_up_start"),
        follow_up_exit=d.get("follow_up_exit"),
        confounders=_str_list(d.get("confounders")),
        covariate_assessment_window=d.get("covariate_assessment_window"),
        confounding_adjustment_method=d.get("confounding_adjustment_method"),
        analytic_method=d.get("analytic_method"),
        missing_data_handling=d.get("missing_data_handling"),
        sensitivity_analyses=_str_list(d.get("sensitivity_analyses")),
        subgroup_analyses=_str_list(d.get("subgroup_analyses")),
        negative_control_analyses=_str_list(d.get("negative_control_analyses")),
        counts=_count_set(d.get("counts")),
    )
    return r if r.model_dump(exclude_none=True, exclude_defaults=True) else None
```

Now wire them into `build_claims`. Inside the `for d in drafts:` loop, after the existing `ckey = ...` line (currently line 121-122) and BEFORE `claim = Claim(`, add:

```python
        estimand = _estimand(d.get("estimand"))
        reasons += _estimand_enum_reasons(estimand)
        grade = _grade(d.get("grade"))
        grade_certainty = (grade.overall_certainty if grade
                           else d.get("grade_certainty"))   # derived, with legacy fallback
        rwe = _rwe(d.get("rwe"))
```

Then in the `Claim(...)` constructor, change the `estimand=_estimand(d.get("estimand")),` line to use the local and add the three new fields (so the constructor block reads):

```python
        claim = Claim(
            claim_id=_claim_id(study_id, outcome, population, intervention, comparator),
            study_id=study_id,
            frame=d.get("frame") or _default_frame(study_type),
            rob_tool=rob_tool,
            intervention=intervention, comparator=comparator,
            outcome=outcome, population=population,
            estimand=estimand,
            data_asset=_data_asset(d.get("data_asset")),
            finding=_finding(d.get("finding")),
            grade=grade,
            grade_certainty=grade_certainty,
            rwe=rwe,
            provenance=Provenance(fetched=fetched) if fetched else None,
            needs_review=bool(reasons),
            review_reasons=sorted(set(reasons)),
            content_key=ckey,
        )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_extract_claims_tier1.py -v`
Expected: PASS (6 passed).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/extract/claims.py tests/test_extract_claims_tier1.py
git commit -m "feat(extract): map GRADE/RWE/5-attr-estimand/facet-codes; estimand enum validate-and-flag"
```

---

### Task 7: build_synthesis helper + run_extract attaches Study.synthesis

**Files:**
- Modify: `src/living_evidence/tools/extract/claims.py` (add `build_synthesis`)
- Modify: `src/living_evidence/tools/pipeline/extract_run.py`
- Test: `tests/test_extract_synthesis.py` (create)

- [ ] **Step 1: Write the failing test**

Create `tests/test_extract_synthesis.py`:

```python
from living_evidence.tools.extract.claims import build_synthesis


def test_build_synthesis_pulls_first_nonempty_synthesis_dict():
    drafts = [
        {"outcome": {"label": "o"}},  # no synthesis key
        {"outcome": {"label": "o2"},
         "synthesis": {"n_studies": 12, "n_participants": 340000,
                       "databases": ["MEDLINE", "Embase"], "model": "random_effects",
                       "heterogeneity_i2": 43.0, "registration_id": "CRD42024000001"}},
    ]
    syn = build_synthesis(drafts)
    assert syn.n_studies == 12
    assert syn.databases == ["MEDLINE", "Embase"]
    assert syn.heterogeneity_i2 == 43.0


def test_build_synthesis_none_when_absent():
    assert build_synthesis([{"outcome": {"label": "o"}}]) is None
    assert build_synthesis([]) is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_extract_synthesis.py -v`
Expected: FAIL with `ImportError: cannot import name 'build_synthesis'`.

- [ ] **Step 3: Add build_synthesis**

In `src/living_evidence/tools/extract/claims.py`, add `Synthesis` to the model import line (append `, Synthesis`), then add at the end of the file:

```python
def build_synthesis(drafts: list[dict[str, Any]]) -> "Synthesis | None":
    """Pull the study-level synthesis block (PRISMA review-level metadata) from
    the first draft that carries a non-empty `synthesis` dict. Synthesis is a
    property of the review paper, not of any single outcome x population claim."""
    for d in drafts:
        s = d.get("synthesis") if isinstance(d, dict) else None
        if not isinstance(s, dict):
            continue
        def _i(k):
            v = s.get(k)
            return int(v) if isinstance(v, int) else None
        def _f(k):
            v = s.get(k)
            return float(v) if isinstance(v, (int, float)) else None
        syn = Synthesis(
            n_studies=_i("n_studies"), n_participants=_i("n_participants"),
            databases=_str_list(s.get("databases")), search_dates=s.get("search_dates"),
            model=s.get("model"), k_estimates=_i("k_estimates"),
            heterogeneity_i2=_f("heterogeneity_i2"), heterogeneity_tau2=_f("heterogeneity_tau2"),
            heterogeneity_q_p=_f("heterogeneity_q_p"),
            pub_bias_assessed=s.get("pub_bias_assessed") if isinstance(s.get("pub_bias_assessed"), bool) else None,
            registration_id=s.get("registration_id"))
        if syn.model_dump(exclude_none=True, exclude_defaults=True):
            return syn
    return None
```

- [ ] **Step 4: Run the new unit test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_extract_synthesis.py -v`
Expected: PASS (2 passed).

- [ ] **Step 5: Wire into run_extract**

In `src/living_evidence/tools/pipeline/extract_run.py`:

Update the import (currently line 17) to:

```python
from living_evidence.tools.extract.claims import build_claims, build_synthesis
```

In `run_extract`, immediately after the `claims = build_claims(...)` call (currently lines 134-136) and before the `for c in claims:` loop, add:

```python
        synthesis = build_synthesis(drafts)
        if synthesis is not None:
            study = study.model_copy(update={"synthesis": synthesis})
            write_node(study, study_path)
```

- [ ] **Step 6: Write an integration test for run_extract attaching synthesis**

Append to `tests/test_extract_synthesis.py`:

```python
from pathlib import Path

from living_evidence.tools.pipeline.extract_run import run_extract
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Study, VenueType


class _SynthExtractor:
    def extract(self, text, scope, title, study_type=None):
        return [{
            "outcome": {"label": "CRC", "quote": "colorectal cancer", "confidence": 0.9},
            "population": {"label": "T2D", "quote": "type 2 diabetes", "confidence": 0.9},
            "intervention": {"label": "GLP-1 RA", "quote": "GLP-1", "confidence": 0.9},
            "synthesis": {"n_studies": 9, "databases": ["MEDLINE"], "model": "random_effects"},
        }]


def test_run_extract_attaches_study_synthesis(tmp_path: Path):
    store = tmp_path
    (store / "studies").mkdir()
    (store / "fulltext").mkdir()
    s = Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
              study_type="synthesis", title="A meta-analysis", body="full text body")
    write_node(s, store / "studies" / "s_1.json")
    (store / "fulltext" / "s_1.txt").write_text("Pooled HR ... MEDLINE ... 9 studies.",
                                                encoding="utf-8")
    run_extract(store, _SynthExtractor())
    out = read_node(store / "studies" / "s_1.json")
    assert out.synthesis is not None
    assert out.synthesis.n_studies == 9
    assert out.synthesis.databases == ["MEDLINE"]
```

- [ ] **Step 7: Run the integration test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_extract_synthesis.py -v`
Expected: PASS (3 passed).

- [ ] **Step 8: Commit**

```bash
git add src/living_evidence/tools/extract/claims.py src/living_evidence/tools/pipeline/extract_run.py tests/test_extract_synthesis.py
git commit -m "feat(extract): build_synthesis + run_extract attaches Study.synthesis (PRISMA)"
```

---

### Task 8: Extractor prompt — emit the new fields (study-type-gated)

**Files:**
- Modify: `src/living_evidence/agent/openrouter_extractor.py`
- Test: `tests/test_openrouter_extractor_prompt.py` (create or extend)

- [ ] **Step 1: Write the failing test**

Create `tests/test_openrouter_extractor_prompt.py`:

```python
from living_evidence.agent.openrouter_extractor import _system_for


def test_base_tail_documents_new_fields():
    sys = _system_for("primary")
    # extended estimand attributes
    assert "variable_endpoint" in sys
    assert "population_summary_measure" in sys
    # per-facet code lists + validation
    assert "code_list" in sys
    assert "validation" in sys
    # RWE methods block
    assert "rwe" in sys
    assert "confounding_adjustment_method" in sys


def test_synthesis_tier_requests_grade_and_synthesis():
    sys = _system_for("synthesis")
    assert "grade" in sys.lower()
    assert "synthesis" in sys.lower()
    # the five GRADE downgrade domains are named
    assert "indirectness" in sys.lower()


def test_case_report_tier_unaffected_and_still_null_findings():
    sys = _system_for("case_report")
    assert "CASE REPORT" in sys
    assert "NULL findings" in sys
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_openrouter_extractor_prompt.py -v`
Expected: FAIL (`variable_endpoint`/`rwe`/`code_list` not in the current `_BASE_TAIL`).

- [ ] **Step 3: Extend the prompt**

In `src/living_evidence/agent/openrouter_extractor.py`, replace `_BASE_TAIL` (lines 55-73) with:

```python
_BASE_TAIL = (
    "From the paper text, extract every distinct claim the study makes, where ONE "
    "claim = ONE (outcome x population) pair. For each claim emit a JSON object "
    "with these fields:\n"
    '  "frame": one of "PICO", "PICO+estimand", "ICO";\n'
    '  "population","intervention","comparator","outcome": each an object '
    '{"label": str, "quote": <verbatim span>, "confidence": 0..1, '
    '"code_list": [str]|omit, "validation": str|null}; comparator may be null; '
    '"outcome" may also carry "level": "clinical"|"surrogate". Use "code_list" for '
    'any ICD/CPT/Read codes that operationalize the concept and "validation" for a '
    'stated algorithm validation / positive predictive value (especially the outcome);\n'
    '  "finding": {"effect": "HR"|"OR"|"RR"|null, "value": number|null, '
    '"ci": [low, high]|null, "direction": str|null, "quote": str};\n'
    '  "estimand": the five ICH E9(R1) attributes when stated: '
    '{"treatment_strategy": str|null, "variable_endpoint": str|null, '
    '"population_summary_measure": str|null, "intercurrent_event_strategy": one of '
    '"treatment_policy"|"composite"|"hypothetical"|"principal_stratum"|"while_on_treatment"|null, '
    '"intercurrent_events": [str], "time_zero": str|null, '
    '"causal_contrast": "ITT"|"per-protocol"|null};\n'
    '  "data_asset": {"source": str|null, "linkage": str|null, "relevance": str|null, '
    '"reliability": str|null};\n'
    '  "rwe": for observational / real-world-evidence / target-trial-emulation '
    'studies, the methods that produced this estimate: {"data_source_name": str|null, '
    '"data_source_version": str|null, "data_source_region": str|null, '
    '"study_period": str|null, "comparator_type": "active_comparator"|"non_user"|"other"|null, '
    '"design_features": [str], "exposure_window": str|null, "washout_window": str|null, '
    '"follow_up_start": str|null, "follow_up_exit": str|null, "confounders": [str], '
    '"covariate_assessment_window": str|null, "confounding_adjustment_method": str|null, '
    '"analytic_method": str|null, "missing_data_handling": str|null, '
    '"sensitivity_analyses": [str], "subgroup_analyses": [str], '
    '"negative_control_analyses": [str], '
    '"counts": {"n_exposed": int|null, "n_comparator": int|null, "n_events": int|null}}.\n'
    "Leave any field value null (or omit a list) if the paper does not state it — a "
    "null is a signal, never a guess. Every non-null label/finding MUST have a "
    "verbatim quote copied from the text. Respond with ONLY a JSON array of claim "
    "objects (empty array if no extractable claim)."
)
```

Replace the `"synthesis"` entry in `_TIER_BLOCKS` (lines 43-49) with one that also requests per-outcome GRADE and a study-level synthesis block:

```python
    "synthesis": (
        "This paper is a SYSTEMATIC REVIEW / META-ANALYSIS: capture the pooled "
        "primary estimate AND each prespecified subgroup as SEPARATE claims, using "
        "the subgroup's specific intervention as the claim's intervention. Prefer "
        "numeric estimates from the results tables and the GRADE summary-of-findings "
        "table over prose paraphrase. For EACH claim, when the paper reports a GRADE "
        "/ certainty-of-evidence assessment for that outcome, add a \"grade\" object: "
        '{"overall_certainty": "high"|"moderate"|"low"|"very_low"|null, '
        '"risk_of_bias","inconsistency","indirectness","imprecision","publication_bias",'
        '"large_effect","dose_response","plausible_confounding": each '
        '{"level": str|null, "reason": str|null}|null, '
        '"relative_effect": {same shape as finding}|null, '
        '"absolute_effect": {"baseline_risk": num|null, "with_intervention": num|null, '
        '"risk_difference": num|null, "unit": str|null}|null, '
        '"n_studies": int|null, "n_participants": int|null}. '
        "Also, on ANY ONE claim, add a study-level \"synthesis\" object describing the "
        'review itself: {"n_studies": int|null, "n_participants": int|null, '
        '"databases": [str], "search_dates": str|null, '
        '"model": "random_effects"|"fixed_effect"|null, "k_estimates": int|null, '
        '"heterogeneity_i2": num|null, "heterogeneity_tau2": num|null, '
        '"heterogeneity_q_p": num|null, "pub_bias_assessed": bool|null, '
        '"registration_id": str|null}.'
    ),
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_openrouter_extractor_prompt.py -v`
Expected: PASS (3 passed).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/agent/openrouter_extractor.py tests/test_openrouter_extractor_prompt.py
git commit -m "feat(agent): extractor prompt emits GRADE/RWE/5-attr-estimand/facet-codes + synthesis block"
```

---

### Task 9: Verifier sees the new fields (brief coverage)

**Files:**
- Modify: `src/living_evidence/agent/openrouter_verifier.py`
- Test: `tests/test_openrouter_verifier_brief.py` (create)

**Context:** `_claim_brief` in `openrouter_verifier.py` builds the short text the verifier LLM checks against the source. New structured findings (GRADE relative/absolute effect, RWE counts) must be visible in the brief or the verifier cannot adjudicate them. This task only extends the brief; verdict logic is unchanged.

- [ ] **Step 1: Read the current brief builder**

Run: `.venv/bin/python -c "import inspect, living_evidence.agent.openrouter_verifier as v; print(inspect.getsource(v._claim_brief))"`
Expected: prints the current `_claim_brief` body (it composes intervention/comparator/outcome/population + finding into a string). Note its exact return-string construction before editing.

- [ ] **Step 2: Write the failing test**

Create `tests/test_openrouter_verifier_brief.py`:

```python
from living_evidence.agent.openrouter_verifier import _claim_brief
from living_evidence.tools.schema.models import (
    Claim, Facet, Finding, GradeAssessment, RWEMethods, CountSet,
)


def _claim(**extra):
    base = dict(claim_id="c_1", study_id="s_1", frame="PICO",
                intervention=Facet(label="GLP-1 RA"), outcome=Facet(label="CRC"),
                population=Facet(label="T2D"),
                finding=Finding(effect="HR", value=0.78, ci=[0.65, 0.94]))
    base.update(extra)
    return Claim(**base)


def test_brief_includes_grade_overall_and_n():
    brief = _claim_brief(_claim(grade=GradeAssessment(overall_certainty="moderate",
                                                       n_studies=7, n_participants=58000)))
    assert "moderate" in brief
    assert "7" in brief


def test_brief_includes_rwe_counts_and_data_source():
    brief = _claim_brief(_claim(rwe=RWEMethods(data_source_name="Optum",
                                               counts=CountSet(n_events=310))))
    assert "Optum" in brief
    assert "310" in brief


def test_brief_without_new_fields_unchanged_shape():
    brief = _claim_brief(_claim())
    assert "GLP-1 RA" in brief and "CRC" in brief   # core still present
```

- [ ] **Step 3: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_openrouter_verifier_brief.py -v`
Expected: FAIL (GRADE/RWE values not in the brief).

- [ ] **Step 4: Extend `_claim_brief`**

In `src/living_evidence/agent/openrouter_verifier.py`, locate `_claim_brief`. After the line that appends the `finding` portion of the brief (the existing finding-formatting line identified in Step 1), append these lines so the brief string also carries GRADE + RWE when present (adapt the variable name `parts`/return-string to match the function's actual accumulator seen in Step 1):

```python
    if claim.grade is not None:
        g = claim.grade
        parts.append(
            f"GRADE: certainty={g.overall_certainty}; "
            f"n_studies={g.n_studies}; n_participants={g.n_participants}"
        )
    if claim.rwe is not None:
        r = claim.rwe
        cnt = r.counts
        parts.append(
            f"RWE: data_source={r.data_source_name}; "
            f"adjustment={r.confounding_adjustment_method}; "
            f"n_events={cnt.n_events if cnt else None}"
        )
```

If `_claim_brief` builds a single f-string rather than a `parts` list, instead append `; GRADE: ...` and `; RWE: ...` fragments to the returned string conditionally before returning. Keep the existing core fields untouched.

- [ ] **Step 5: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_openrouter_verifier_brief.py -v`
Expected: PASS (3 passed).

- [ ] **Step 6: Commit**

```bash
git add src/living_evidence/agent/openrouter_verifier.py tests/test_openrouter_verifier_brief.py
git commit -m "feat(agent): verifier brief surfaces GRADE certainty/n and RWE source/counts"
```

---

### Task 10: Review UI surfaces GRADE structure + RWE + synthesis

**Files:**
- Modify: `src/living_evidence/tools/review/generate.py`
- Modify: `src/living_evidence/tools/review/template.html`
- Test: `tests/test_review_generate_tier1.py` (create)

**Context:** `generate.py` builds the JSON payload spliced into the static `template.html` `__DATA__` token. The robust, testable contract is the payload (not DOM). This task adds `grade` + `rwe` to each claim payload and `synthesis` to each study payload, and adds a minimal template render block so a human reviewer can see them.

- [ ] **Step 1: Write the failing test**

Create `tests/test_review_generate_tier1.py`:

```python
import json
from pathlib import Path

from living_evidence.tools.review.generate import generate_review_html
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import (
    Claim, Facet, Finding, GradeAssessment, RWEMethods, CountSet, Synthesis,
    Study, VenueType,
)


def _extract_payload(html_path: Path) -> dict:
    html = html_path.read_text(encoding="utf-8")
    marker = '<script id="data" type="application/json">'
    # generate.py splices into __DATA__; locate the JSON object in the script body.
    start = html.index("{", html.index("studies"))
    # Simpler: re-derive by reading the unique payload line. Fall back to bracket scan.
    raise NotImplementedError  # replaced below


def test_payload_carries_grade_rwe_and_synthesis(tmp_path: Path):
    store = tmp_path
    (store / "studies").mkdir()
    (store / "claims").mkdir()
    (store / "fulltext").mkdir()
    s = Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
              study_type="synthesis", title="MA", body="text",
              synthesis=Synthesis(n_studies=9, databases=["MEDLINE"], model="random_effects"))
    write_node(s, store / "studies" / "s_1.json")
    c = Claim(claim_id="c_1", study_id="s_1", frame="PICO",
              intervention=Facet(label="GLP-1 RA"), outcome=Facet(label="CRC"),
              population=Facet(label="T2D"),
              finding=Finding(effect="HR", value=0.78, ci=[0.65, 0.94]),
              grade=GradeAssessment(overall_certainty="moderate", n_studies=7),
              grade_certainty="moderate",
              rwe=RWEMethods(data_source_name="Optum", counts=CountSet(n_events=310)))
    write_node(c, store / "claims" / "c_1.json")

    out = generate_review_html(store, "demo")
    html = out.read_text(encoding="utf-8")
    # The data payload is spliced as a single JSON object; assert the new keys/values
    # are present in the rendered file (escaped </ -> <\/ does not affect these).
    assert '"grade"' in html
    assert '"overall_certainty": "moderate"' in html or '"overall_certainty":"moderate"' in html
    assert '"synthesis"' in html
    assert "Optum" in html
    assert '"n_events": 310' in html or '"n_events":310' in html
```

(Delete the unused `_extract_payload` stub before running — it is only a reminder that asserting on the raw HTML string is sufficient here.)

- [ ] **Step 2: Run test to verify it fails**

First remove the `_extract_payload` function from the test file (it raises). Then run:
`.venv/bin/python -m pytest tests/test_review_generate_tier1.py -v`
Expected: FAIL (`"grade"` / `"synthesis"` not in payload).

- [ ] **Step 3: Extend the payload in generate.py**

In `src/living_evidence/tools/review/generate.py`:

Replace `_claim_payload` (lines 36-45) with:

```python
def _grade_payload(g) -> dict | None:
    if g is None:
        return None
    def _dom(d):
        return {"level": d.level, "reason": d.reason} if d else None
    re = g.relative_effect
    ae = g.absolute_effect
    return {
        "overall_certainty": g.overall_certainty,
        "risk_of_bias": _dom(g.risk_of_bias), "inconsistency": _dom(g.inconsistency),
        "indirectness": _dom(g.indirectness), "imprecision": _dom(g.imprecision),
        "publication_bias": _dom(g.publication_bias), "large_effect": _dom(g.large_effect),
        "dose_response": _dom(g.dose_response), "plausible_confounding": _dom(g.plausible_confounding),
        "relative_effect": ({"effect": re.effect, "value": re.value, "ci": re.ci} if re else None),
        "absolute_effect": ({"baseline_risk": ae.baseline_risk,
                             "with_intervention": ae.with_intervention,
                             "risk_difference": ae.risk_difference, "unit": ae.unit} if ae else None),
        "n_studies": g.n_studies, "n_participants": g.n_participants,
    }


def _rwe_payload(r) -> dict | None:
    if r is None:
        return None
    c = r.counts
    return {
        "data_source_name": r.data_source_name, "comparator_type": r.comparator_type,
        "design_features": r.design_features,
        "confounding_adjustment_method": r.confounding_adjustment_method,
        "confounders": r.confounders, "analytic_method": r.analytic_method,
        "sensitivity_analyses": r.sensitivity_analyses,
        "negative_control_analyses": r.negative_control_analyses,
        "counts": ({"n_exposed": c.n_exposed, "n_comparator": c.n_comparator,
                    "n_events": c.n_events} if c else None),
    }


def _claim_payload(c) -> dict:
    fn = c.finding
    return {
        "content_key": c.content_key, "claim_id": c.claim_id,
        "intervention": _facet(c.intervention), "comparator": _facet(c.comparator),
        "outcome": _facet(c.outcome),
        "finding": ({"effect": fn.effect, "value": fn.value, "ci": fn.ci, "quote": fn.quote}
                    if fn else None),
        "grade": _grade_payload(c.grade),
        "grade_certainty": c.grade_certainty,
        "rwe": _rwe_payload(c.rwe),
        "needs_review": c.needs_review,
    }
```

In `generate_review_html`, in the per-study dict (the `studies.append({...})` block, lines 60-65), add a `synthesis` key after `"study_type"`:

```python
            "synthesis": (s.synthesis.model_dump() if s.synthesis else None),
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_review_generate_tier1.py -v`
Expected: PASS (1 passed).

- [ ] **Step 5: Add a minimal render block to template.html**

In `src/living_evidence/tools/review/template.html`, find where a claim's `finding` is rendered (search for `finding` in the file's JS render function). Directly after the finding render, add a GRADE + RWE render that runs when present. Add this JS inside the claim-rendering function (adapt the helper names to the file's existing render helpers; use `el`/`document.createElement` consistent with the file):

```javascript
      // --- GRADE (per-outcome certainty) ---
      if (claim.grade && claim.grade.overall_certainty) {
        const g = claim.grade;
        const domains = ["risk_of_bias","inconsistency","indirectness","imprecision",
                         "publication_bias","large_effect","dose_response","plausible_confounding"]
          .filter(k => g[k] && g[k].level)
          .map(k => `${k.replace(/_/g," ")}: ${g[k].level}${g[k].reason ? " ("+g[k].reason+")" : ""}`)
          .join("; ");
        const abs = g.absolute_effect;
        const absTxt = abs ? ` | absolute: ${abs.risk_difference} ${abs.unit||""}` : "";
        const gradeDiv = document.createElement("div");
        gradeDiv.className = "grade";
        gradeDiv.innerHTML = `<b>GRADE:</b> ${g.overall_certainty}` +
          (g.n_studies ? ` (${g.n_studies} studies, ${g.n_participants||"?"} pts)` : "") +
          (domains ? `<br><span class="muted">${domains}</span>` : "") + absTxt;
        claimEl.appendChild(gradeDiv);
      }
      // --- RWE methods ---
      if (claim.rwe) {
        const r = claim.rwe, c = r.counts;
        const bits = [];
        if (r.data_source_name) bits.push(`source: ${r.data_source_name}`);
        if (r.comparator_type) bits.push(`comparator: ${r.comparator_type}`);
        if (r.confounding_adjustment_method) bits.push(`adjustment: ${r.confounding_adjustment_method}`);
        if (c && (c.n_exposed||c.n_comparator||c.n_events))
          bits.push(`n: ${c.n_exposed||"?"}/${c.n_comparator||"?"} events ${c.n_events||"?"}`);
        if (bits.length) {
          const rweDiv = document.createElement("div");
          rweDiv.className = "rwe";
          rweDiv.innerHTML = `<b>RWE:</b> <span class="muted">${bits.join(" · ")}</span>`;
          claimEl.appendChild(rweDiv);
        }
      }
```

And where the per-study header is rendered (search for `study_type` or `title` in the render), add a synthesis line when present:

```javascript
      if (study.synthesis) {
        const sy = study.synthesis;
        const synDiv = document.createElement("div");
        synDiv.className = "synthesis muted";
        synDiv.textContent = `Synthesis: ${sy.n_studies||"?"} studies, ` +
          `${sy.n_participants||"?"} pts; ${(sy.databases||[]).join(", ")}; ` +
          `${sy.model||""}${sy.heterogeneity_i2!=null ? "; I²="+sy.heterogeneity_i2+"%" : ""}` +
          `${sy.registration_id ? "; reg "+sy.registration_id : ""}`;
        studyHeaderEl.appendChild(synDiv);
      }
```

> Note for the implementer: `claimEl`, `studyHeaderEl`, and the helper conventions above are placeholders for the template's ACTUAL element variables — open `template.html`, find the claim-render and study-header-render sites, and bind to the real variables/append targets there. The payload keys (`claim.grade`, `claim.rwe`, `study.synthesis`) are fixed by Step 3 and are the contract.

- [ ] **Step 6: Regenerate against the live store and eyeball it**

```bash
.venv/bin/python -m living_evidence.tools.schema.cli review-ui --store stores/glp1-cancer --slug glp1-cancer
open stores/glp1-cancer/review-glp1-cancer.html
```
Expected: the synthesis study (tirzepatide meta-analysis) shows GRADE certainty + a Synthesis header line for any re-extracted claims; older claims without the new fields render exactly as before (no GRADE/RWE blocks). If a render error appears in the browser console, fix the element bindings.

- [ ] **Step 7: Commit**

```bash
git add src/living_evidence/tools/review/generate.py src/living_evidence/tools/review/template.html tests/test_review_generate_tier1.py
git commit -m "feat(review): surface GRADE structure, RWE methods, and synthesis in the validation UI"
```

---

### Task 11: Back-compat + full-suite gate

**Files:**
- Test: `tests/test_schema_backcompat_tier1.py` (create)

- [ ] **Step 1: Write a legacy-node load test**

Create `tests/test_schema_backcompat_tier1.py`:

```python
import json
from pathlib import Path

from living_evidence.tools.schema.mdio import read_node


def test_legacy_claim_json_without_new_fields_loads(tmp_path: Path):
    # A claim node written before Tier 1 (no grade/rwe/code_list/extended estimand).
    legacy = {
        "node_type": "claim", "claim_id": "c_old", "study_id": "s_old", "frame": "PICO",
        "intervention": {"label": "GLP-1 RA"}, "outcome": {"label": "CRC"},
        "population": {"label": "T2D"},
        "grade_certainty": "low",   # old flat string still present
    }
    p = tmp_path / "c_old.json"
    p.write_text(json.dumps(legacy), encoding="utf-8")
    c = read_node(p)
    assert c.claim_id == "c_old"
    assert c.grade is None              # new structured field defaults
    assert c.grade_certainty == "low"   # legacy string preserved
    assert c.rwe is None
    assert c.outcome.code_list == []
    assert c.estimand is None


def test_legacy_study_json_without_synthesis_loads(tmp_path: Path):
    legacy = {"node_type": "study", "study_id": "s_old",
              "venue_type": "peer-reviewed-journal"}
    p = tmp_path / "s_old.json"
    p.write_text(json.dumps(legacy), encoding="utf-8")
    s = read_node(p)
    assert s.study_id == "s_old"
    assert s.synthesis is None
```

- [ ] **Step 2: Run the back-compat test**

Run: `.venv/bin/python -m pytest tests/test_schema_backcompat_tier1.py -v`
Expected: PASS (2 passed).

- [ ] **Step 3: Run the FULL suite**

Run: `.venv/bin/python -m pytest -q`
Expected: PASS — 249 prior tests + the new Tier-1 tests, zero failures. If any prior test asserted the exact shape of `_claim_payload` or `_BASE_TAIL`, update it to include the new keys (these are additive; no behavior removed).

- [ ] **Step 4: Commit**

```bash
git add tests/test_schema_backcompat_tier1.py
git commit -m "test: Tier-1 schema back-compat (legacy nodes load; new fields default)"
```

---

## Self-Review

**1. Spec coverage (spec §3 deltas → tasks):**
- 3a GradeAssessment → Task 1 (model) + Task 6 (mapping, derived string) + Task 9 (verifier) + Task 10 (UI). ✓
- 3b Synthesis on Study → Task 2 (model) + Task 7 (build_synthesis + run_extract) + Task 10 (UI). ✓
- 3c Estimand → 5 ICH attrs + validate-and-flag enums → Task 3 (model) + Task 6 (mapping + `_estimand_enum_reasons`). ✓
- 3d RWEMethods (folds TTE) → Task 5 (model) + Task 6 (mapping) + Task 8 (prompt) + Task 9/10. ✓
- 3e per-Facet code_list/validation → Task 4 (model) + Task 6 (`_facet`) + Task 8 (prompt). ✓
- Extractor emits new fields → Task 8. ✓
- Back-compat (optional/defaulted, legacy load) → Task 11. ✓
- Tier 2 (RCTMethods, Transparency) correctly EXCLUDED. ✓

**2. Placeholder scan:** No "TBD"/"handle edge cases". The two template-binding notes (Task 10 Steps 5) are explicit "bind to the real variable" instructions with the fixed payload contract stated — acceptable because the payload (the tested contract) is fully specified; only DOM element names are environment-specific. Task 9 Step 1 reads the real `_claim_brief` source before editing precisely because its accumulator shape must be matched, not guessed.

**3. Type consistency:** Field names are identical across model definition, `claims.py` mapping, extractor prompt JSON spec, verifier brief, and UI payload: `grade`, `grade_certainty`, `rwe`, `synthesis`, `variable_endpoint`, `population_summary_measure`, `intercurrent_events`, `code_list`, `validation`, `confounding_adjustment_method`, `negative_control_analyses`, `counts.{n_exposed,n_comparator,n_events}`, `heterogeneity_i2/tau2/q_p`. `Synthesis.model` is a plain string field (note: shadows none of pydantic's reserved names; `model_dump`/`model_copy` are methods, `model` as a data field is allowed in pydantic v2). Enum vocab lives only in `claims.py` (`_ICE_STRATEGIES`, `_CAUSAL_CONTRASTS`) — single source. ✓
</content>
</invoke>
