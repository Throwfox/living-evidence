"""Estimate labels are stored one file per claim, beside the claims."""
from living_evidence.tools.schema.models import (
    Claim, Estimand, EstimateAttributes, Facet, Finding, RWEMethods,
)
from living_evidence.tools.synthesis.labels import (
    EstimateLabel, LabelSource, inputs_sha256, label_inputs, labels_dir, read_label,
    write_label,
)


def _claim(**overrides):
    base = dict(
        claim_id="c_1", study_id="s_1", frame="PICO",
        population=Facet(label="Adults with type 2 diabetes"),
        intervention=Facet(label="GLP-1 RA"), comparator=Facet(label="DPP-4 inhibitors"),
        outcome=Facet(label="thyroid cancer", is_primary=True),
        finding=Finding(effect="HR", value=1.2, ci=[0.9, 1.6], quote="HR 1.20 (0.90-1.60)"),
        estimate_attributes=EstimateAttributes(analysis_id="primary", estimator="Cox",
                                               comparison_direction="GLP-1 RA vs DPP-4i"),
        estimand=Estimand(causal_contrast="ITT"),
        rwe=RWEMethods(confounding_adjustment_method="propensity score matching",
                       confounders=["age", "sex", "HbA1c"]),
    )
    base.update(overrides)
    return Claim(**base)


def _label(**overrides):
    base = dict(claim_id="c_1", study_id="s_1", analysis_type="main",
                adjustment="fully_adjusted", population_scope="whole", author_primary=True,
                orientation="as_listed", inputs_sha256="abc",
                source=LabelSource(models=["a", "b"], judge=None, agreement="agreed",
                                   prompt_version="estimate-label-v1"))
    base.update(overrides)
    return EstimateLabel(**base)


def test_inputs_carry_what_the_model_needs_and_nothing_volatile():
    inputs = label_inputs(_claim())
    assert inputs["comparator"] == "DPP-4 inhibitors"
    assert inputs["stated_comparison"] == "GLP-1 RA vs DPP-4i"
    assert inputs["outcome_is_primary"] is True and inputs["confounders"] == 3
    assert inputs["causal_contrast"] == "ITT" and inputs["quote"] == "HR 1.20 (0.90-1.60)"
    assert "claim_id" not in inputs          # the same finding re-extracted keeps its label


def test_the_inputs_hash_changes_only_when_the_inputs_change():
    same = inputs_sha256(label_inputs(_claim()))
    assert same == inputs_sha256(label_inputs(_claim(claim_id="c_other")))
    changed = _claim(finding=Finding(effect="HR", value=1.3, ci=[0.9, 1.6], quote="x"))
    assert inputs_sha256(label_inputs(changed)) != same


def test_a_claim_with_no_comparator_or_methods_still_has_inputs():
    bare = Claim(claim_id="c_2", study_id="s_1", frame="ICO", population=Facet(label="p"),
                 intervention=Facet(label="i"), outcome=Facet(label="o"),
                 finding=Finding(effect="HR", value=1.0))
    inputs = label_inputs(bare)
    assert inputs["comparator"] is None and inputs["confounders"] == 0


def test_label_round_trips_through_the_store(tmp_path):
    path = write_label(tmp_path, _label())
    assert path == labels_dir(tmp_path) / "c_1.json"
    loaded = read_label(tmp_path, "c_1")
    assert loaded == _label() and loaded.reviewed is False


def test_a_missing_or_damaged_label_reads_as_none(tmp_path):
    assert read_label(tmp_path, "c_absent") is None
    labels_dir(tmp_path).mkdir(parents=True)
    (labels_dir(tmp_path) / "c_bad.json").write_text("{not json", encoding="utf-8")
    assert read_label(tmp_path, "c_bad") is None
