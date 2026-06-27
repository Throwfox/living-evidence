"""Map reconciled extractor draft dicts onto Claim schema nodes.

The extractor backend returns loose draft dicts (one per outcome x population),
each field {label/value, quote, confidence} with nulls allowed and a `_review`
list of fields the judge could not confidently resolve. This module turns those
into validated Claim nodes: deterministic claim_id, Facet/Finding/Estimand/
DataAsset mapping, and a needs_review flag aggregating judge `_review` markers,
missing required facets, and low-confidence facets.
"""
from __future__ import annotations

import hashlib
from typing import Any

from living_evidence.tools.review.identity import claim_content_key
from living_evidence.tools.schema.models import (
    AbsoluteEffect, Arm, Claim, CountSet, DataAsset, Estimand, Facet, Finding,
    GradeAssessment, GradeDomain, Provenance, RCTMethods, RWEMethods, Synthesis,
    Transparency,
)

# Facets below this confidence are surfaced for human review.
_LOW_CONFIDENCE = 0.70
_PLACEHOLDER = "(unspecified)"


def _facet(d: Any) -> Facet | None:
    if not isinstance(d, dict):
        return None
    label = d.get("label")
    if not label:
        return None
    code_list = d.get("code_list")
    code_list = [str(x) for x in code_list] if isinstance(code_list, (list, tuple)) else []
    ip = d.get("is_primary")
    return Facet(label=str(label), code=d.get("code"), quote=d.get("quote"),
                 confidence=d.get("confidence"), level=d.get("level"),
                 code_list=code_list, validation=d.get("validation"),
                 is_primary=ip if isinstance(ip, bool) else None)


def _finding(d: Any) -> Finding | None:
    if not isinstance(d, dict):
        return None
    ci = d.get("ci")
    ci = [float(x) for x in ci] if isinstance(ci, (list, tuple)) and len(ci) == 2 else None
    if d.get("effect") is None and d.get("value") is None and not d.get("quote"):
        return None
    val = d.get("value")
    return Finding(effect=d.get("effect"),
                   value=float(val) if isinstance(val, (int, float)) else None,
                   ci=ci, direction=d.get("direction"), quote=d.get("quote"))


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


def _arm(d: Any) -> "Arm | None":
    if not isinstance(d, dict) or not d.get("label"):
        return None
    def _i(k):
        v = d.get(k)
        return int(v) if isinstance(v, int) and not isinstance(v, bool) else None
    return Arm(label=str(d["label"]), n_randomized=_i("n_randomized"),
               n_analyzed=_i("n_analyzed"))


def _rct(d: Any) -> "RCTMethods | None":
    if not isinstance(d, dict):
        return None
    arms = [a for a in (_arm(x) for x in (d.get("arms") or [])) if a is not None]
    r = RCTMethods(
        registration_id=d.get("registration_id"),
        randomization_method=d.get("randomization_method"),
        allocation_concealment=d.get("allocation_concealment"),
        blinding=_str_list(d.get("blinding")),
        arms=arms,
        analysis_set=d.get("analysis_set"),
        harms=_str_list(d.get("harms")))
    return r if r.model_dump(exclude_none=True, exclude_defaults=True) else None


def build_transparency(drafts: list[dict[str, Any]]) -> "Transparency | None":
    """Pull the study-level transparency block (funding/conflicts/availability)
    from the first draft that carries a non-empty `transparency` dict. Cross-
    cutting (any study type), like build_synthesis."""
    for d in drafts:
        t = d.get("transparency") if isinstance(d, dict) else None
        if not isinstance(t, dict):
            continue
        tr = Transparency(funding=t.get("funding"), conflicts=t.get("conflicts"),
                          code_availability=t.get("code_availability"),
                          protocol_url=t.get("protocol_url"),
                          data_sharing=t.get("data_sharing"))
        if tr.model_dump(exclude_none=True, exclude_defaults=True):
            return tr
    return None


def _data_asset(d: Any) -> DataAsset | None:
    if not isinstance(d, dict) or not any(d.get(k) for k in
            ("relevance", "reliability", "source", "linkage")):
        return None
    return DataAsset(relevance=d.get("relevance"), reliability=d.get("reliability"),
                     source=d.get("source"), linkage=d.get("linkage"))


def _claim_id(study_id: str, outcome: Facet, population: Facet,
              intervention: Facet, comparator: Facet | None) -> str:
    """Grain = study x outcome x population x intervention x comparator.

    Intervention + comparator MUST be in the key: a meta-analysis reports the
    main estimate (e.g. all incretin therapy) plus per-drug subgroups (GLP-1 RA,
    tirzepatide) for the SAME outcome x population -- omitting intervention made
    them collide on one claim_id and silently overwrite each other.
    """
    comp = comparator.label.lower() if comparator else ""
    seed = "|".join([study_id, outcome.label.lower(), population.label.lower(),
                     intervention.label.lower(), comp])
    return "c_" + hashlib.sha1(seed.encode()).hexdigest()[:10]


def _default_frame(study_type: str | None) -> str:
    return "ICO" if study_type == "case_report" else "PICO"


def _rob_tool(study_type: str | None, pub_types: list[str] | None) -> str | None:
    """Route the risk-of-bias TOOL by design (rob_rating itself stays human/null).
    RCT -> RoB 2; observational primary -> ROBINS-I; systematic review -> AMSTAR 2;
    case report -> none."""
    pts = {(p or "").lower() for p in (pub_types or [])}
    if "randomized controlled trial" in pts:
        return "RoB 2"
    if study_type == "synthesis":
        return "AMSTAR 2"
    if study_type == "primary":
        return "ROBINS-I"
    return None


def build_claims(study_id: str, drafts: list[dict[str, Any]],
                 fetched: str | None = None, study_key: str | None = None,
                 study_type: str | None = None,
                 pub_types: list[str] | None = None) -> list[Claim]:
    """Build Claim nodes from reconciled draft dicts for one study. `study_type`
    sets the default `frame` and (with `pub_types`) the `rob_tool`."""
    rob_tool = _rob_tool(study_type, pub_types)
    claims: list[Claim] = []
    for d in drafts:
        reasons: list[str] = list(d.get("_review") or [])

        outcome = _facet(d.get("outcome")) or Facet(label=_PLACEHOLDER)
        population = _facet(d.get("population")) or Facet(label=_PLACEHOLDER)
        intervention = _facet(d.get("intervention")) or Facet(label=_PLACEHOLDER)
        comparator = _facet(d.get("comparator"))

        for name, f in (("outcome", outcome), ("population", population),
                        ("intervention", intervention)):
            if f.label == _PLACEHOLDER:
                reasons.append(f"missing required facet: {name}")
            elif f.confidence is not None and f.confidence < _LOW_CONFIDENCE:
                reasons.append(f"low-confidence {name} ({f.confidence})")

        ckey = claim_content_key(study_key, outcome, intervention, comparator,
                                 population) if study_key else None

        estimand = _estimand(d.get("estimand"))
        reasons += _estimand_enum_reasons(estimand)
        grade = _grade(d.get("grade"))
        grade_certainty = (grade.overall_certainty if grade
                           else d.get("grade_certainty"))   # derived, with legacy fallback
        rwe = _rwe(d.get("rwe"))
        rct = _rct(d.get("rct"))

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
            rct=rct,
            provenance=Provenance(fetched=fetched) if fetched else None,
            needs_review=bool(reasons),
            review_reasons=sorted(set(reasons)),
            content_key=ckey,
        )
        claims.append(claim)
    return claims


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
