"""The coding step: which labels reach the models, what rules decide, what a claim ends up with."""
import json

import pytest

from living_evidence.agent.concept_coder import LabelCode
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Claim, Facet, Finding, Study
from living_evidence.tools.synthesis.code_run import plan_codes, run_codes
from living_evidence.tools.synthesis.codes import codes_dir, read_codes
from living_evidence.tools.synthesis.profile import load_profile
from living_evidence.tools.synthesis.vocabulary import InMemoryVocabulary
from tests.test_synthesis_grouping import CONCEPTS, PARENTS

VOCAB = InMemoryVocabulary(CONCEPTS, PARENTS)
T2D, GLP1, DPP4, THYROID, CANCER, DEATH = 320, 102, 103, 302, 301, 310
KNOWN = {
    ("population", "Adults with type 2 diabetes"): LabelCode([T2D], "condition", False, "coded", "agreed"),
    ("intervention", "GLP-1 RA use"): LabelCode([GLP1], "drug_class", False, "coded", "agreed"),
    ("comparator", "DPP-4 inhibitor users"): LabelCode([DPP4], "drug_class", False, "coded", "agreed"),
    ("outcome", "Thyroid cancer"): LabelCode([THYROID], "condition", False, "coded", "agreed"),
    ("comparator", "Non-users"): LabelCode([], "non_use", True, "unspecified", "none"),
    ("population", "GLP-1 RA initiators"): LabelCode([], "unspecified", False, "unspecified", "none"),
    ("outcome", "Breast cancer mortality"): LabelCode([DEATH, 306], "condition", False, "coded", "agreed"),
    ("population", "Adults with obesity"): LabelCode([321], "condition", False, "coded", "agreed"),
}


class _Coder:
    model_a, model_b, judge_model = "openai/gpt-6-luna", "anthropic/claude-haiku-5.5", "openai/gpt-6.1-terra"

    def __init__(self, known=KNOWN, cached=()):
        self.known, self.cached, self.calls = dict(known), set(cached), []

    def code(self, facet, label):
        self.calls.append((facet, label))
        return self.known.get((facet, label), LabelCode(status="failed"))

    def split_is_cached(self, facet, label):
        return (facet, label) in self.cached


def _claim(claim_id, study_id="s_1", population="Adults with type 2 diabetes",
           intervention="GLP-1 RA use", comparator="DPP-4 inhibitor users", outcome="Thyroid cancer"):
    return Claim(claim_id=claim_id, study_id=study_id, frame="PICO",
                 population=Facet(label=population), intervention=Facet(label=intervention),
                 comparator=Facet(label=comparator) if comparator else None,
                 outcome=Facet(label=outcome), finding=Finding(effect="HR", value=1.0))


def _store(tmp_path, claims):
    store = tmp_path / "store"
    (store / "studies").mkdir(parents=True)
    (store / "claims").mkdir()
    for study_id in {c.study_id for c in claims}:
        write_node(Study(study_id=study_id, venue_type="peer-reviewed-journal", title="T"),
                   store / "studies" / f"{study_id}.json")
    for claim in claims:
        write_node(claim, store / "claims" / f"{claim.claim_id}.json")
    return store


def _run(store, coder=None, **kw):
    return run_codes(store, coder or _Coder(), load_profile(), VOCAB, **kw)


def test_each_distinct_label_is_coded_once_and_every_claim_gets_its_codes(tmp_path):
    store = _store(tmp_path, [_claim("c_1"), _claim("c_2"), _claim("c_3")])
    coder = _Coder()
    result = _run(store, coder, vocabulary_release="test release")
    assert len(coder.calls) == 4                       # four labels, three claims
    codes = read_codes(store, "c_2")
    assert codes.population.concept_ids == [T2D] and codes.outcome.concept_ids == [THYROID]
    assert codes.comparator.concept_ids == [DPP4] and codes.vocabulary_release == "test release"
    assert result["claims"] == 3 and result["claims_fully_coded"] == 3


@pytest.mark.parametrize("label,composite,concept", [
    ("Obesity-related cancers (13 types)", "obesity_associated_cancers", CANCER),
    ("Cancer-specific mortality", "cancer_death", DEATH),
])
def test_a_composite_outcome_is_decided_by_rule_without_a_model(tmp_path, label, composite, concept):
    store = _store(tmp_path, [_claim("c_1", outcome=label)])
    coder = _Coder()
    _run(store, coder)
    outcome = read_codes(store, "c_1").outcome
    assert outcome.composite == composite and outcome.concept_ids == [concept]
    assert outcome.source == "rule" and ("outcome", label) not in coder.calls


def test_death_from_a_named_cancer_goes_to_the_models_to_keep_its_site(tmp_path):
    store = _store(tmp_path, [_claim("c_1", outcome="Breast cancer mortality")])
    coder = _Coder()
    _run(store, coder)
    outcome = read_codes(store, "c_1").outcome
    assert ("outcome", "Breast cancer mortality") in coder.calls
    assert outcome.concept_ids == [DEATH, 306] and outcome.composite is None


def test_a_negative_control_outcome_is_marked_and_not_coded(tmp_path):
    store = _store(tmp_path, [_claim("c_1", outcome="Cataract surgery (negative control outcome)")])
    coder = _Coder()
    _run(store, coder)
    outcome = read_codes(store, "c_1").outcome
    assert outcome.negative_control and not any(f == "outcome" for f, _ in coder.calls)


def test_a_non_use_arm_with_no_drug_named_takes_the_other_arms_drug(tmp_path):
    store = _store(tmp_path, [_claim("c_1", comparator="Non-users")])
    _run(store)
    comparator = read_codes(store, "c_1").comparator
    assert comparator.concept_ids == [GLP1] and comparator.negated
    assert comparator.concept_type == "non_use" and comparator.source == "context"


def test_a_population_named_only_by_drug_use_inherits_the_studys_population(tmp_path):
    store = _store(tmp_path, [_claim("c_1"), _claim("c_2"),
                              _claim("c_3", population="GLP-1 RA initiators")])
    _run(store)
    population = read_codes(store, "c_3").population
    assert population.concept_ids == [T2D] and population.source == "study"


def test_no_inheritance_when_the_studys_coded_populations_are_split(tmp_path):
    # Half type 2 diabetes, half obesity: neither reaches two thirds.
    store = _store(tmp_path, [_claim("c_1"), _claim("c_2", population="Adults with obesity"),
                              _claim("c_3", population="GLP-1 RA initiators")])
    _run(store)
    assert read_codes(store, "c_3").population.status == "uncoded"


def test_a_claim_with_no_comparator_has_none(tmp_path):
    store = _store(tmp_path, [_claim("c_1", comparator=None)])
    _run(store)
    assert read_codes(store, "c_1").comparator is None


def test_a_label_the_models_could_not_code_is_reported_and_left_uncoded(tmp_path):
    store = _store(tmp_path, [_claim("c_1", outcome="Something unreadable")])
    result = _run(store)
    assert read_codes(store, "c_1").outcome.status == "uncoded"
    assert result["labels_failed"] == [["outcome", "Something unreadable"]]
    assert result["claims_fully_coded"] == 0


def test_labels_are_coded_concurrently_with_the_same_result(tmp_path):
    claims = [_claim(f"c_{i}") for i in range(12)]
    one = _run(_store(tmp_path / "a", claims), workers=1)
    many = _run(_store(tmp_path / "b", claims), workers=6)
    assert {k: v for k, v in one.items() if k != "store"} == {
        k: v for k, v in many.items() if k != "store"}


def test_the_dry_run_counts_labels_for_the_models_and_writes_nothing(tmp_path):
    store = _store(tmp_path, [_claim("c_1"), _claim("c_2", outcome="Obesity-related cancers")])
    coder = _Coder(cached={("population", "Adults with type 2 diabetes")})
    plan = plan_codes(store, coder, load_profile(), VOCAB)
    assert plan["dry_run"] is True and plan["distinct_labels"] == 5
    assert plan["decided_by_rule"] == 1 and plan["already_coded"] == 1 and plan["to_code"] == 3
    assert plan["estimated_cost_usd"]["expected"] > 0
    assert coder.calls == [] and not codes_dir(store).exists()


def test_one_label_that_raises_does_not_stop_the_run(tmp_path):
    class _Raising(_Coder):
        def code(self, facet, label):
            if label == "Thyroid cancer":
                raise TypeError("'bool' object is not iterable")
            return super().code(facet, label)

    store = _store(tmp_path, [_claim("c_1"), _claim("c_2", outcome="Breast cancer mortality")])
    result = _run(store, _Raising())
    assert result["labels_failed"] == [["outcome", "Thyroid cancer"]]
    assert read_codes(store, "c_1").outcome.status == "uncoded"
    assert read_codes(store, "c_2").outcome.status == "coded"


def test_a_population_the_models_failed_on_is_not_filled_from_the_study(tmp_path):
    store = _store(tmp_path, [_claim("c_1"), _claim("c_2"),
                              _claim("c_3", population="Unreadable cohort description")])
    result = _run(store)
    population = read_codes(store, "c_3").population
    assert population.status == "uncoded" and population.concept_ids == []
    assert population.coder_status == "failed"
    assert result["populations_inherited_from_study"] == 0
