from pathlib import Path
from living_evidence.tools.mismatch.cluster import (
    build_clusters, _agreement, _direction_from_finding)


def test_agreement_logic():
    # Derived directions keep uncertain and unknown evidence distinct.
    assert _agreement(["increase", "increase"])["verdict"] == "concordant"
    assert _agreement(["increase", "decrease"])["verdict"] == "conflicting"
    assert _agreement(["none", "none"])["verdict"] == "concordant"
    assert _agreement(["increase", None])["verdict"] == "mixed"
    assert _agreement(["increase", "uncertain"])["verdict"] == "mixed"
    out = _agreement(["increase", "decrease", "none"])
    assert out["verdict"] == "conflicting"
    assert out["directions"]["increase"] == 1 and out["directions"]["decrease"] == 1
    assert out["directions"]["none"] == 1


def test_direction_from_finding_ci_ratio():
    # ratio measure: null = 1.0
    assert _direction_from_finding("HR", 0.85, [0.70, 0.95]) == "decrease"  # hi < 1
    assert _direction_from_finding("RR", 2.7, [1.31, 5.56]) == "increase"   # lo > 1
    assert _direction_from_finding("OR", 1.22, [0.22, 6.8]) == "uncertain"  # spans 1
    assert _direction_from_finding("OR", 1.46, [0.64, 3.35]) == "uncertain" # spans 1


def test_direction_from_finding_ci_difference():
    # difference / md / rd / beta / change measure: null = 0.0
    assert _direction_from_finding("mean difference", -2.0, [-3.0, -1.0]) == "decrease"
    assert _direction_from_finding("RD", 0.05, [0.01, 0.09]) == "increase"
    assert _direction_from_finding("beta", 0.1, [-0.2, 0.4]) == "uncertain"  # spans 0


def test_direction_from_finding_value_only():
    # no usable CI -> fall back to point value
    assert _direction_from_finding("HR", 0.5, None) == "decrease"
    assert _direction_from_finding("HR", 1.5, None) == "increase"
    assert _direction_from_finding("HR", 1.0, None) == "none"
    assert _direction_from_finding("mean difference", -3.0, None) == "decrease"
    assert _direction_from_finding("mean difference", 0.0, None) == "none"
    # indeterminate: no value and no usable CI
    assert _direction_from_finding("HR", None, None) is None
    assert _direction_from_finding("HR", None, [0.5, None]) is None


def test_agreement_retains_uncertainty_for_two_null_spanning_ci(tmp_path):
    rows = [
        {"effect": "OR", "value": 1.22, "ci": [0.22, 6.8]},
        {"effect": "OR", "value": 1.46, "ci": [0.64, 3.35]},
    ]
    dirs = [_direction_from_finding(r["effect"], r["value"], r["ci"]) for r in rows]
    assert dirs == ["uncertain", "uncertain"]
    assert _agreement(dirs)["verdict"] == "mixed"


def test_agreement_conflicting_decrease_vs_increase():
    # HR 0.26 [0.08,0.91] (decrease) + RR 2.7 [1.31,5.56] (increase) -> conflicting
    rows = [
        {"effect": "HR", "value": 0.26, "ci": [0.08, 0.91]},
        {"effect": "RR", "value": 2.7, "ci": [1.31, 5.56]},
    ]
    dirs = [_direction_from_finding(r["effect"], r["value"], r["ci"]) for r in rows]
    assert dirs == ["decrease", "increase"]
    assert _agreement(dirs)["verdict"] == "conflicting"


def test_direction_from_finding_no_effect_type():
    # When effect is None or empty, cannot determine null point or if value is an effect
    # estimate vs raw count -> must return None (indeterminate).
    assert _direction_from_finding(None, 16.1, None) is None
    assert _direction_from_finding("", 16.1, None) is None
    assert _direction_from_finding(None, 1.7, None) is None
    assert _direction_from_finding("", 1.7, None) is None
    assert _direction_from_finding(None, 1.0, None) is None


def test_direction_from_finding_no_effect_regressions():
    # Regressions: real effect types still work as before.
    assert _direction_from_finding("HR", 0.26, [0.08, 0.91]) == "decrease"
    assert _direction_from_finding("RR", 2.7, [1.31, 5.56]) == "increase"
    assert _direction_from_finding("OR", 1.22, [0.22, 6.8]) == "uncertain"


def test_unknown_and_raw_effect_names_do_not_assume_ratio_null():
    assert _direction_from_finding("incidence rate", 16.1, [12.0, 20.0]) is None
    assert _direction_from_finding("custom effect", 1.7, [1.2, 2.0]) is None


def test_absolute_risk_reduction_uses_reversed_orientation():
    assert _direction_from_finding("absolute risk reduction", 0.05,
                                   [0.01, 0.09]) == "decrease"


def test_agreement_no_spurious_conflicting_with_unknown():
    # When some findings have no effect type (unknown direction), cluster should
    # not yield "conflicting" just because other findings show a direction.
    # Cluster: [HR 0.26 decrease, None/16.1 -> unknown, None/1.7 -> unknown]
    dirs = ["decrease", None, None]
    agg = _agreement(dirs)
    assert agg["verdict"] == "mixed"  # not "conflicting"
    assert agg["directions"]["decrease"] == 1
    assert agg["directions"]["unknown"] == 2


def test_cluster_comparison_rows(tmp_path):
    from living_evidence.tools.schema.mdio import write_node
    from living_evidence.tools.schema.models import (
        CanonicalQuestion, QuestionKey, StudySystem, Claim, Facet, Finding, Study, VenueType)
    for d in ("studies", "claims", "canonical_question"):
        (tmp_path / d).mkdir()
    vroot = tmp_path / "vocab"; vroot.mkdir()
    for d in ("outcomes", "populations", "comparators", "interventions"):
        (vroot / f"{d}.json").write_text("[]", encoding="utf-8")
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                     study_type="primary", title="Study One"), tmp_path / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="i", code="glp1-ra"),
                     outcome=Facet(label="o", code="MACE"),
                     population=Facet(label="p", code="t2d"),
                     finding=Finding(effect="HR", value=0.85, ci=[0.70, 1.03], direction="protective")),
               tmp_path / "claims" / "c_1.json")
    write_node(CanonicalQuestion(question_id="q_a",
        key=QuestionKey(population="t2d", intervention="glp1-ra", comparator="non-user",
                        outcome="MACE", study_system=StudySystem("human")),
        label="q_a", status="validated", answered_by=["c_1"]),
        tmp_path / "canonical_question" / "q_a.json")
    res = build_clusters(tmp_path, threshold=0.25, vocab_root=vroot)
    cl = res["clusters"][0]
    assert cl["comparison"][0]["study_title"] == "Study One"
    assert cl["comparison"][0]["value"] == 0.85
    assert cl["comparison"][0]["direction"] == "protective"
    assert cl["comparison"][0]["derived_direction"] == "uncertain"
    assert cl["comparison"][0]["direction_assessment"]["measure"] == "HR"
    assert cl["agreement"]["verdict"] == "mixed"
    assert cl["agreement"]["n_studies"] == 1
