import json

from living_evidence.tools.claims.hierarchy import (
    attach_hierarchy, compatibility, materialize_hierarchy, pooling_set_assessment,
    view_projection,
)
from living_evidence.tools.extract.chunks import consolidate_drafts
from living_evidence.tools.extract.claims import build_claims
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import (
    Claim, ClaimRelevance, EstimateAttributes, Facet, Finding,
)


def _claim(cid, intervention="Drug A", *, time_frame=None, effect="HR"):
    return attach_hierarchy(Claim(
        claim_id=cid, study_id="s_1", frame="PICO",
        population=Facet(label="Adults"), intervention=Facet(label=intervention),
        comparator=Facet(label="Placebo"), outcome=Facet(label="Cancer incidence"),
        finding=Finding(effect=effect, value=0.8, quote="HR 0.8"),
        estimate_attributes=EstimateAttributes(time_frame=time_frame,
                                                outcome_measure="incidence"),
        relevance=ClaimRelevance(disposition="protocol_specific", reason="in scope"),
    ))


def test_family_is_outcome_population_but_estimand_is_contrast_specific():
    a, b = _claim("c_a"), _claim("c_b", intervention="Drug B")
    assert a.claim_family_id == b.claim_family_id
    assert a.estimand_id != b.estimand_id
    assert a.estimate_id != b.estimate_id


def test_estimator_changes_estimate_not_estimand_and_time_changes_estimand():
    base = _claim("c_a", time_frame="1 year")
    sensitivity = base.model_copy(deep=True)
    sensitivity.estimate_attributes.estimator = "adjusted Cox sensitivity model"
    sensitivity = attach_hierarchy(sensitivity)
    later = _claim("c_b", time_frame="5 years")
    assert base.estimand_id == sensitivity.estimand_id
    assert base.estimate_id != sensitivity.estimate_id
    assert base.estimand_id != later.estimand_id


def test_unknown_is_not_compatible_and_different_timepoints_do_not_consolidate():
    unknown_a, unknown_b = _claim("c_a"), _claim("c_b")
    verdict = compatibility(unknown_a, unknown_b)
    assert verdict["compatible"] is False
    assert "time_frame" in verdict["missing"]
    base = {
        "population": {"label": "Adults"}, "intervention": {"label": "Drug"},
        "comparator": {"label": "Placebo"}, "outcome": {"label": "Cancer"},
    }
    drafts, conflicts = consolidate_drafts([
        {**base, "estimate_attributes": {"time_frame": "1 year"}},
        {**base, "estimate_attributes": {"time_frame": "5 years"}},
    ])
    assert len(drafts) == 2 and conflicts == []


def test_build_claims_stamps_all_three_scopes():
    draft = {
        "population": {"label": "Adults"}, "intervention": {"label": "Drug"},
        "comparator": {"label": "Placebo"}, "outcome": {"label": "Cancer"},
        "finding": {"effect": "HR", "value": 0.8, "quote": "HR 0.8"},
        "estimate_attributes": {"analysis_id": "primary", "arm_ids": ["A", "P"]},
    }
    claim = build_claims("s_1", [draft])[0]
    assert set(claim.review_keys) == {"family", "estimand", "estimate"}
    assert claim.estimate_id.startswith("ce_")


def test_copy_migration_is_non_destructive_and_idempotent(tmp_path):
    source, target = tmp_path / "source", tmp_path / "target"
    (source / "claims").mkdir(parents=True)
    claim = _claim("c_a", time_frame="1 year")
    write_node(claim, source / "claims" / "c_a.json")
    before = (source / "claims" / "c_a.json").read_bytes()
    first = materialize_hierarchy(source, target)
    second = materialize_hierarchy(source, target)
    assert (source / "claims" / "c_a.json").read_bytes() == before
    assert first["destructive"] is False and second["idempotent_reuse"] is True
    assert len(list((target / "claim_families").glob("*.json"))) == 1
    assert len(list((target / "estimands").glob("*.json"))) == 1


def test_three_arm_shared_control_requires_dependency_aware_method():
    a = _claim("c_a", intervention="Drug A", time_frame="1 year")
    b = _claim("c_b", intervention="Drug B", time_frame="1 year")
    a.estimate_attributes.shared_control_id = "placebo-arm"
    b.estimate_attributes.shared_control_id = "placebo-arm"
    a.estimate_attributes.arm_ids = ["drug-a", "placebo-arm"]
    b.estimate_attributes.arm_ids = ["drug-b", "placebo-arm"]
    result = pooling_set_assessment([a, b])
    assert result["naive_independence_allowed"] is False
    assert result["shared_control_dependencies"]["placebo-arm"] == ["c_a", "c_b"]


def test_view_switch_does_not_mutate_children():
    claims = [_claim("c_a"), _claim("c_b", intervention="Drug B")]
    before = [claim.model_dump_json() for claim in claims]
    family = view_projection(claims, "outcome_population")
    contrast = view_projection(claims, "contrast_specific")
    after = [claim.model_dump_json() for claim in claims]
    assert before == after
    assert family[0]["child_count"] == 2 and len(contrast) == 2
