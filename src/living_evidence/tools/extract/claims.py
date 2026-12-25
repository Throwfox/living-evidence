"""Map reconciled extractor draft dicts onto Claim schema nodes.

The extractor backend returns loose draft dicts (one per atomic estimate),
each field {label/value, quote, confidence} with nulls allowed and a `_review`
list of fields the judge could not confidently resolve. This module turns those
into validated Claim nodes: deterministic claim_id, Facet/Finding/Estimand/
DataAsset mapping, and a needs_review flag aggregating judge `_review` markers,
missing required facets, and low-confidence facets.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from decimal import Decimal
from typing import Any

from living_evidence.tools.claim_policy import (
    RELEVANCE_PROMPT_VERSION, assess_claim_content_parts, coerce_claim_relevance,
)
from living_evidence.tools.claims.hierarchy import attach_hierarchy
from living_evidence.tools.review.identity import claim_content_key
from living_evidence.tools.schema.models import (
    AbsoluteEffect, Arm, Claim, CountSet, DataAsset, Estimand, EstimateAttributes, EvidenceSpan,
    Facet, Finding, GradeAssessment, GradeDomain, Provenance, RCTMethods,
    RWEMethods, SourceDisagreement, Synthesis, Transparency,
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


def _coerce_ci(value: Any) -> list[float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    try:
        ci = [float(value[0]), float(value[1])]
    except (TypeError, ValueError, OverflowError):
        return None
    return ci if all(math.isfinite(x) for x in ci) else None


def _finding(d: Any) -> Finding | None:
    if not isinstance(d, dict):
        return None
    ci = _coerce_ci(d.get("ci"))
    if d.get("effect") is None and d.get("value") is None and not d.get("quote"):
        return None
    val = d.get("value")
    return Finding(effect=d.get("effect"),
                   value=float(val) if isinstance(val, (int, float)) else None,
                   ci=ci, direction=d.get("direction"), quote=d.get("quote"),
                   source_disagreement=source_disagreement(
                       d.get("source_disagreement"), noted_by="extractor"))


def _text_or_none(value: Any) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        value = str(value)
    return (value.strip() or None) if isinstance(value, str) else None


def source_disagreement(d: Any, *, noted_by: str) -> SourceDisagreement | None:
    """A model's note that the prose and a table or figure print different
    numbers for one result. Kept only when it names the other numbers, and when
    the two are not the same numbers printed with more or fewer decimals."""
    if not isinstance(d, dict):
        return None
    other = _text_or_none(d.get("other_value"))
    text = _text_or_none(d.get("text_value"))
    if other is None or (text is not None and same_printed_numbers(text, other)):
        return None
    return SourceDisagreement(
        text_value=text, other_value=other,
        other_source=_text_or_none(d.get("other_source")),
        other_quote=_text_or_none(d.get("other_quote")), noted_by=noted_by)


_PRINTED_NUMBER = re.compile(r"\d+(?:\.\d+)?")


def same_printed_numbers(first: str, second: str) -> bool:
    """True when two printed values carry the same numbers, allowing one to be
    rounded to fewer decimals: "0.67 (0.59-0.75)" and "0.665 (0.593, 0.745)"."""
    a = _PRINTED_NUMBER.findall(first.replace("95%", " "))
    b = _PRINTED_NUMBER.findall(second.replace("95%", " "))
    if not a or len(a) != len(b):
        return False
    for x, y in zip(a, b):
        decimals = min(len(x.partition(".")[2]), len(y.partition(".")[2]))
        if abs(Decimal(x) - Decimal(y)) > Decimal(5).scaleb(-decimals - 1):
            return False
    return True


def printed_value_has(printed: str, value: float) -> bool:
    """True when one of the numbers in a printed value is this number."""
    return any(float(n) == float(value)
               for n in _PRINTED_NUMBER.findall(printed.replace("95%", " ")))


def _estimand(d: Any) -> Estimand | None:
    keys = ("time_zero", "treatment_strategy", "causal_contrast",
            "intercurrent_event_strategy", "variable_endpoint",
            "population_summary_measure", "intercurrent_events", "comparator_strategy",
            "time_frame", "outcome_measure", "analysis_population")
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
        causal_contrast=d.get("causal_contrast"),
        comparator_strategy=d.get("comparator_strategy"),
        time_frame=d.get("time_frame"),
        outcome_measure=d.get("outcome_measure"),
        analysis_population=d.get("analysis_population"))


def _estimate_attributes(d: Any) -> EstimateAttributes:
    if not isinstance(d, dict):
        return EstimateAttributes()
    arms = d.get("arm_ids")
    return EstimateAttributes(
        analysis_id=d.get("analysis_id"),
        arm_ids=[str(value) for value in arms] if isinstance(arms, (list, tuple)) else [],
        shared_control_id=d.get("shared_control_id"),
        comparison_direction=d.get("comparison_direction"),
        analysis_population=d.get("analysis_population"),
        estimator=d.get("estimator"),
        time_frame=d.get("time_frame"),
        outcome_measure=d.get("outcome_measure"),
    )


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


def _collision_id(base_id: str, draft: dict[str, Any], occurrence: int) -> str:
    """Create a deterministic technical ID that prevents duplicate-key overwrite.

    This does not decide the future parent/child claim model. It only preserves
    every extracted estimate and flags the ambiguous identity for review.
    """
    payload = json.dumps(draft, sort_keys=True, ensure_ascii=False, default=str)
    seed = f"{base_id}|{occurrence}|{payload}"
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
                 pub_types: list[str] | None = None,
                 collision_audit: list[dict[str, Any]] | None = None,
                 scope: str | None = None,
                 input_reference: dict[str, Any] | None = None,
                 extractor_backend: str | None = None,
                 extractor_model: str | None = None,
                 relevance_prompt_version: str = RELEVANCE_PROMPT_VERSION) -> list[Claim]:
    """Build Claim nodes from reconciled draft dicts for one study. `study_type`
    sets the default `frame` and (with `pub_types`) the `rob_tool`."""
    rob_tool = _rob_tool(study_type, pub_types)
    claims: list[Claim] = []
    base_positions: dict[str, int] = {}
    base_draft_indices: dict[str, int] = {}
    payload_positions: dict[str, dict[str, int]] = {}
    payload_draft_indices: dict[str, dict[str, int]] = {}
    used_ids: set[str] = set()
    for draft_index, d in enumerate(drafts):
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
        estimate_attributes = _estimate_attributes(d.get("estimate_attributes"))
        reasons += _estimand_enum_reasons(estimand)
        grade = _grade(d.get("grade"))
        grade_certainty = (grade.overall_certainty if grade
                           else d.get("grade_certainty"))   # derived, with legacy fallback
        rwe = _rwe(d.get("rwe"))
        rct = _rct(d.get("rct"))
        raw_finding = d.get("finding")
        finding = _finding(raw_finding)
        if (isinstance(raw_finding, dict) and raw_finding.get("ci") is not None and
                _coerce_ci(raw_finding.get("ci")) is None):
            reasons.append("invalid confidence interval omitted")
        relevance = coerce_claim_relevance(
            d.get("claim_relevance"), scope=scope,
            input_reference=input_reference, backend=extractor_backend,
            model=extractor_model, prompt_version=relevance_prompt_version,
        )
        content_assessment = assess_claim_content_parts(
            population=population, intervention=intervention,
            outcome=outcome, finding=finding,
        )
        if relevance.disposition == "uncertain":
            reasons.append(f"claim relevance: uncertain — {relevance.reason}")
        if content_assessment.disposition == "insufficient_content":
            reasons += [f"claim content: {reason}" for reason in content_assessment.reasons]

        base_id = _claim_id(study_id, outcome, population, intervention, comparator)
        canonical_payload = json.dumps(d, sort_keys=True, ensure_ascii=False, default=str)
        claim_id = base_id
        if base_id in used_ids:
            prior_position = payload_positions[base_id].get(canonical_payload)
            if prior_position is not None:
                kept = claims[prior_position]
                if collision_audit is not None:
                    collision_audit.append({
                        "study_id": study_id, "base_claim_id": base_id,
                        "disposition": "identical_merged",
                        "kept_claim_id": kept.claim_id,
                        "duplicate_draft_index": draft_index,
                        "provenance": {"draft_indices": [
                            payload_draft_indices[base_id][canonical_payload], draft_index]},
                    })
                continue
            collision_reason = (
                "claim identity collision: same study/outcome/population/"
                f"intervention/comparator ({base_id})"
            )
            first_index = base_positions[base_id]
            first = claims[first_index]
            claims[first_index] = first.model_copy(update={
                "needs_review": True,
                "review_reasons": sorted(set([*first.review_reasons, collision_reason])),
            })
            reasons.append(collision_reason)
            occurrence = draft_index + 1
            claim_id = _collision_id(base_id, d, occurrence)
            while claim_id in used_ids:
                occurrence += 1
                claim_id = _collision_id(base_id, d, occurrence)
            if collision_audit is not None:
                collision_audit.append({
                    "study_id": study_id, "base_claim_id": base_id,
                    "disposition": "differing_quarantined",
                    "claim_ids": [claims[first_index].claim_id, claim_id],
                    "draft_indices": [base_draft_indices[base_id], draft_index],
                    "reason": collision_reason,
                })
        else:
            base_positions[base_id] = len(claims)
            base_draft_indices[base_id] = draft_index
            payload_positions[base_id] = {}
            payload_draft_indices[base_id] = {}

        evidence = []
        for raw_evidence in d.get("_source_evidence") or []:
            if not isinstance(raw_evidence, dict):
                continue
            try:
                evidence.append(EvidenceSpan.model_validate(raw_evidence))
            except (TypeError, ValueError):
                reasons.append("invalid source evidence anchor")

        claim = Claim(
            claim_id=claim_id,
            study_id=study_id,
            frame=d.get("frame") or _default_frame(study_type),
            rob_tool=rob_tool,
            intervention=intervention, comparator=comparator,
            outcome=outcome, population=population,
            estimand=estimand,
            estimate_attributes=estimate_attributes,
            data_asset=_data_asset(d.get("data_asset")),
            finding=finding,
            grade=grade,
            grade_certainty=grade_certainty,
            rwe=rwe,
            rct=rct,
            provenance=Provenance(fetched=fetched) if fetched else None,
            needs_review=bool(reasons),
            review_reasons=sorted(set(reasons)),
            content_key=ckey,
            relevance=relevance,
            content_assessment=content_assessment,
            evidence=evidence,
        )
        claim = attach_hierarchy(claim, study_key=study_key)
        claims.append(claim)
        used_ids.add(claim_id)
        payload_positions[base_id][canonical_payload] = len(claims) - 1
        payload_draft_indices[base_id][canonical_payload] = draft_index
    return claims


def draft_error(draft: Any, study_type: str | None = None) -> str | None:
    """Why this model draft is unusable, or None when it is usable.

    A draft is what the extraction model returned for one finding. It is run
    through every step a run applies to drafts (merging across chunks, the
    study-level synthesis and transparency blocks, and building the claim), so
    that a response which would raise later is caught here, before it is cached
    or counted as a success. Any exception means the draft is unusable.
    """
    if not isinstance(draft, dict):
        return f"draft is {type(draft).__name__}, expected an object"
    from living_evidence.tools.extract.chunks import consolidate_drafts
    try:
        consolidate_drafts([draft])
        build_synthesis([draft])
        build_transparency([draft])
        build_claims("s_validation", [draft], study_type=study_type)
    except Exception as exc:  # noqa: BLE001 - any failure here is the finding
        # pydantic's first lines name the field at fault.
        lines = [line.strip() for line in str(exc).splitlines() if line.strip()]
        return (f"{type(exc).__name__}: " + " ".join(lines[:3]))[:300]
    return None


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
