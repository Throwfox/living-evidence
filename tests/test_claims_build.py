from living_evidence.tools.extract.claims import build_claims
from living_evidence.tools.schema.models import Claim

FULL = {
    "claim_relevance": {"disposition": "protocol_specific", "reason": "matches protocol"},
    "frame": "PICO+estimand",
    "population": {"label": "obese nondiabetic adults", "quote": "obese adults", "confidence": 0.9},
    "intervention": {"label": "semaglutide", "quote": "semaglutide users", "confidence": 0.95},
    "comparator": {"label": "non-users", "quote": "vs non-users", "confidence": 0.9},
    "outcome": {"label": "colorectal cancer incidence", "level": "clinical",
                "quote": "incident CRC", "confidence": 0.92},
    "finding": {"effect": "HR", "value": 0.82, "ci": [0.71, 0.95], "direction": "lower",
                "quote": "HR 0.82"},
    "estimand": {"causal_contrast": "ITT", "time_zero": "first dispensing"},
    "data_asset": {"source": "claims", "linkage": "deterministic"},
    "_review": [],
}


def test_build_full_claim():
    c = build_claims("s_1", [FULL], fetched="full-text")[0]
    assert isinstance(c, Claim)
    assert c.study_id == "s_1" and c.claim_id.startswith("c_")
    assert c.outcome.label == "colorectal cancer incidence" and c.outcome.level == "clinical"
    assert c.intervention.label == "semaglutide"
    assert c.comparator.label == "non-users"
    assert c.finding.effect == "HR" and c.finding.value == 0.82 and c.finding.ci == [0.71, 0.95]
    assert c.estimand.causal_contrast == "ITT"
    assert c.data_asset.source == "claims"
    assert c.provenance.fetched == "full-text"
    assert c.needs_review is False


def test_deterministic_claim_id():
    a = build_claims("s_1", [FULL])[0]
    b = build_claims("s_1", [FULL])[0]
    assert a.claim_id == b.claim_id


def test_judge_review_markers_flag_claim():
    d = {**FULL, "_review": ["comparator"]}
    c = build_claims("s_1", [d])[0]
    assert c.needs_review is True and "comparator" in c.review_reasons


def test_missing_required_facet_flags_review():
    d = {**FULL, "outcome": None}
    c = build_claims("s_1", [d])[0]
    assert c.outcome.label == "(unspecified)"
    assert c.needs_review is True
    assert any("missing required facet: outcome" in r for r in c.review_reasons)


def test_low_confidence_facet_flags_review():
    d = {**FULL, "population": {"label": "adults", "confidence": 0.4}}
    c = build_claims("s_1", [d])[0]
    assert c.needs_review is True
    assert any("low-confidence population" in r for r in c.review_reasons)


def test_comparator_optional_absent():
    d = {**FULL}; d.pop("comparator")
    c = build_claims("s_1", [d])[0]
    assert c.comparator is None and c.needs_review is False


def test_same_outcome_population_different_intervention_no_collision():
    # Meta-analysis: main estimate + per-drug subgroups share outcome x population
    # but differ by intervention. They must NOT collide on one claim_id.
    base_o = {"label": "Thyroid cancer incidence", "quote": "thyroid cancer", "confidence": 1.0}
    base_p = {"label": "Adults", "quote": "adults", "confidence": 1.0}
    main = {"outcome": base_o, "population": base_p,
            "intervention": {"label": "All incretin therapy", "confidence": 1.0},
            "finding": {"effect": "OR", "value": 1.52, "ci": [0.86, 2.68], "quote": "1.52"}}
    sub = {"outcome": base_o, "population": base_p,
           "intervention": {"label": "Tirzepatide", "confidence": 1.0},
           "finding": {"effect": "OR", "value": 2.50, "ci": [0.49, 12.86], "quote": "2.50"}}
    claims = build_claims("s_1", [main, sub])
    ids = {c.claim_id for c in claims}
    assert len(claims) == 2 and len(ids) == 2          # no collision
    by_iv = {c.intervention.label: c.finding.value for c in claims}
    assert by_iv["All incretin therapy"] == 1.52 and by_iv["Tirzepatide"] == 2.50


def test_same_pico_different_estimates_are_preserved_and_flagged():
    first = {**FULL, "finding": {"effect": "HR", "value": 0.82,
                                  "ci": [0.71, 0.95], "quote": "HR 0.82"}}
    second = {**FULL, "finding": {"effect": "HR", "value": 0.91,
                                   "ci": [0.80, 1.03], "quote": "HR 0.91"}}
    claims = build_claims("s_1", [first, second])
    repeated = build_claims("s_1", [first, second])
    assert len({c.claim_id for c in claims}) == 2
    assert [c.claim_id for c in claims] == [c.claim_id for c in repeated]
    assert {c.finding.value for c in claims} == {0.82, 0.91}
    assert all(c.needs_review for c in claims)
    assert all(any("claim identity collision" in r for r in c.review_reasons)
               for c in claims)


def test_identical_collision_is_merged_with_audit_provenance():
    audit = []
    claims = build_claims("s_1", [FULL, dict(FULL)], collision_audit=audit)
    assert len(claims) == 1
    assert claims[0].needs_review is False
    assert audit[0]["disposition"] == "identical_merged"
    assert audit[0]["provenance"]["draft_indices"] == [0, 1]


def test_identical_nonbase_collision_is_merged_with_its_matching_variant():
    first = {**FULL, "finding": {"effect": "HR", "value": 0.82,
                                  "ci": [0.71, 0.95], "quote": "HR 0.82"}}
    second = {**FULL, "finding": {"effect": "HR", "value": 0.91,
                                   "ci": [0.80, 1.03], "quote": "HR 0.91"}}
    audit = []
    claims = build_claims("s_1", [first, second, dict(second)], collision_audit=audit)
    assert len(claims) == 2
    merged = [x for x in audit if x["disposition"] == "identical_merged"]
    assert len(merged) == 1
    assert merged[0]["kept_claim_id"] == claims[1].claim_id
    assert merged[0]["provenance"]["draft_indices"] == [1, 2]


def test_build_claim_stamps_content_key():
    from living_evidence.tools.review.identity import claim_content_key
    from living_evidence.tools.schema.models import Facet
    c = build_claims("s_1", [FULL], study_key="pmid:42252247")[0]
    expected = claim_content_key("pmid:42252247",
                                 Facet(label=c.outcome.label),
                                 Facet(label=c.intervention.label),
                                 Facet(label=c.comparator.label),
                                 Facet(label=c.population.label))
    assert c.content_key == expected


def test_frame_default_by_study_type():
    d = {k: v for k, v in FULL.items() if k != "frame"}  # no explicit frame
    assert build_claims("s_1", [d], study_type="case_report")[0].frame == "ICO"
    assert build_claims("s_1", [d], study_type="primary")[0].frame == "PICO"
    # explicit frame in the draft still wins
    assert build_claims("s_1", [FULL], study_type="case_report")[0].frame == FULL["frame"]


def test_rob_tool_routing():
    assert build_claims("s_1", [FULL], study_type="primary",
                        pub_types=["Randomized Controlled Trial"])[0].rob_tool == "RoB 2"
    assert build_claims("s_1", [FULL], study_type="primary",
                        pub_types=["Journal Article"])[0].rob_tool == "ROBINS-I"
    assert build_claims("s_1", [FULL], study_type="synthesis")[0].rob_tool == "AMSTAR 2"
    assert build_claims("s_1", [FULL], study_type="case_report")[0].rob_tool is None
