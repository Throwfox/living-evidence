"""Placing a coded finding into a question, or into a bin that forms no question."""
import pytest

from living_evidence.tools.synthesis.codes import (
    CodedFacet, StandardCodes, read_codes, write_codes,
)
from living_evidence.tools.synthesis.grouping import Grouper
from living_evidence.tools.synthesis.profile import load_profile
from living_evidence.tools.synthesis.vocabulary import Concept, InMemoryVocabulary

C = Concept
CONCEPTS = [
    # ATC classes
    C(100, "ATC", "A10", "DRUGS USED IN DIABETES", "ATC 2nd"),
    C(101, "ATC", "A10B", "BLOOD GLUCOSE LOWERING DRUGS, EXCL. INSULINS", "ATC 3rd"),
    C(102, "ATC", "A10BJ", "GLP-1 analogues", "ATC 4th"),
    C(103, "ATC", "A10BH", "DPP-4 inhibitors", "ATC 4th"),
    C(104, "ATC", "A10BX", "Other blood glucose lowering drugs", "ATC 4th"),
    C(105, "ATC", "A10A", "INSULINS AND ANALOGUES", "ATC 3rd"),
    C(106, "ATC", "A10AE", "Insulins, long-acting", "ATC 4th"),
    C(107, "ATC", "A10BA", "Biguanides", "ATC 4th"),
    # ATC codes for single drugs and for a combination product: as in the real
    # vocabulary, semaglutide sits under its own code and under an insulin combination.
    C(110, "ATC", "A10BJ06", "semaglutide; oral, parenteral", "ATC 5th"),
    C(111, "ATC", "A10AE57", "insulin icodec and semaglutide; parenteral", "ATC 5th"),
    C(112, "ATC", "A10AE04", "insulin glargine; parenteral", "ATC 5th"),
    C(113, "ATC", "A10BX16", "tirzepatide; parenteral", "ATC 5th"),
    # ingredients
    C(200, "RxNorm", "1991302", "semaglutide", "Ingredient"),
    C(201, "RxNorm", "475968", "liraglutide", "Ingredient"),
    C(202, "RxNorm", "593411", "sitagliptin", "Ingredient"),
    C(203, "RxNorm", "2601723", "tirzepatide", "Ingredient"),
    C(204, "RxNorm", "274783", "insulin glargine", "Ingredient"),
    C(205, "RxNorm", "6809", "metformin", "Ingredient"),
    # conditions and outcomes
    C(300, "SNOMED", "55342001", "Neoplastic disease"),
    C(301, "SNOMED", "363346000", "Malignant neoplastic disease"),
    C(302, "SNOMED", "363478007", "Malignant tumor of thyroid gland"),
    C(303, "SNOMED", "M1", "Medullary thyroid carcinoma"),
    C(304, "SNOMED", "R1", "Malignant tumor of adrenal gland"),      # in scope, not a listed site
    C(305, "SNOMED", "B1", "Thyroid nodule"),                        # a neoplasm, not malignant
    C(306, "SNOMED", "254837009", "Malignant tumor of breast"),
    C(310, "SNOMED", "419620001", "Death"),
    C(311, "SNOMED", "HF", "Heart failure"),
    C(320, "SNOMED", "44054006", "Type 2 diabetes mellitus"),
    C(321, "SNOMED", "414916001", "Obesity"),
    C(322, "SNOMED", "714628002", "Prediabetes"),
    C(323, "SNOMED", "PCOS", "Polycystic ovary syndrome"),
    C(330, "SNOMED", "430715008", "Bariatric operative procedure"),
    C(331, "SNOMED", "87604009", "Sleeve resection of stomach"),
    C(332, "SNOMED", "LIFE", "Lifestyle education"),
    # Two site anchors that share a descendant. The profile lists melanoma before
    # skin; skin has the smaller concept id.
    C(340, "SNOMED", "372130007", "Malignant neoplasm of skin"),
    C(341, "SNOMED", "372244006", "Malignant melanoma"),
    C(342, "SNOMED", "MSK", "Malignant melanoma of skin"),
    C(343, "SNOMED", "NMSC", "Non-melanoma skin cancer"),
]
PARENTS = {101: [100], 102: [101], 103: [101], 104: [101], 107: [101], 105: [100], 106: [105],
           110: [102], 111: [106], 112: [106], 113: [104],
           200: [110, 111], 201: [102], 202: [103], 203: [113], 204: [112], 205: [107],
           301: [300], 302: [301], 303: [302], 304: [301], 305: [300], 306: [301],
           340: [301], 341: [301], 342: [340, 341], 343: [340]}
GROUPER = Grouper(load_profile(), InMemoryVocabulary(CONCEPTS, PARENTS))


def _facet(*ids, label="x", **kw):
    return CodedFacet(label=label, concept_ids=list(ids), status="coded" if ids else "uncoded", **kw)


def _codes(population=(320,), intervention=(102,), comparator=(103,), outcome=(302,), **kw):
    def as_facet(value):
        return value if isinstance(value, CodedFacet) or value is None else _facet(*value)
    return StandardCodes(claim_id="c_1", study_id="s_1", population=as_facet(population),
                         intervention=as_facet(intervention), comparator=as_facet(comparator),
                         outcome=as_facet(outcome), **kw)


def _place(**kw):
    return GROUPER.place(_codes(**kw))


def test_a_class_level_finding_lands_in_its_question():
    p = _place()
    assert p.bin is None
    assert p.question == ("t2d", "A10BJ", "A10BH", "thyroid", "new")
    assert p.at_question_level and not p.single_drug and not p.index_is_comparator


# --- population ------------------------------------------------------------------------

@pytest.mark.parametrize("population,group", [
    ((320,), "t2d"), ((320, 321), "t2d"),          # requiring type 2 diabetes wins over weight
    ((321,), "obesity"), ((322,), "prediabetes"), ((323,), "other"), ((), "not_coded"),
])
def test_population_group(population, group):
    assert _place(population=population).question[0] == group


def test_a_negated_population_does_not_join_the_group_it_names():
    # "adults without type 2 diabetes"
    assert _place(population=_facet(320, negated=True)).question[0] == "other"


# --- drugs -----------------------------------------------------------------------------

def test_a_single_drug_joins_its_class_and_is_marked_narrower():
    p = _place(intervention=(200,))
    assert p.question[1] == "A10BJ" and p.intervention.specific_label == "semaglutide"
    assert not p.at_question_level and p.single_drug


def test_a_drug_is_classed_by_its_own_atc_code_not_by_a_combination_product():
    # Semaglutide is also an ingredient of an insulin combination; it is still a GLP-1 RA.
    p = _place(intervention=(200,))
    assert p.question[1] == "A10BJ" and p.intervention.is_index


def test_a_single_drug_coded_by_its_atc_code_is_classed_like_the_ingredient():
    assert _place(intervention=(110,)).question[1] == "A10BJ"
    assert _place(intervention=(110,)).single_drug
    assert _place(intervention=(113,)).question[1] == "tirzepatide"


def test_classes_use_the_profiles_plain_names_when_it_gives_them():
    p = _place(comparator=(204,))
    assert p.intervention.label == "GLP-1 RA" and p.comparator.label == "Insulins"
    assert _place(comparator=(107,)).comparator.label == "Biguanides (metformin)"
    # A class the profile does not name keeps the vocabulary's own name.
    assert _place(comparator=(106,)).comparator.key == "A10A"
    assert _place(comparator=(100,)).comparator.label == "Any diabetes drug (mixed)"


def test_insulins_form_one_class():
    assert _place(comparator=(204,)).question[2] == "A10A"
    assert _place(comparator=(106,)).question[2] == "A10A"


def test_tirzepatide_is_its_own_class_and_an_index_drug():
    p = _place(intervention=(203,))
    assert p.question[1] == "tirzepatide" and p.intervention.is_index
    assert p.intervention.specific is None and p.at_question_level   # it is the class


def test_a_broader_class_stays_at_its_own_level():
    assert _place(comparator=(101,)).question[2] == "A10B"


def test_a_combination_arm_is_its_own_class():
    p = _place(intervention=(102, 205))
    assert p.question[1] == "A10BA+A10BJ" and p.intervention.kind == "combination"


def test_two_drugs_of_one_class_are_that_class():
    assert _place(intervention=(200, 201)).question[1] == "A10BJ"


# --- non-drug comparators ---------------------------------------------------------------

@pytest.mark.parametrize("comparator,key", [
    (_facet(102, negated=True, concept_type="non_use"), "non_use"),
    (_facet(concept_type="placebo"), "placebo_usual_care"),
    (_facet(concept_type="usual_care"), "placebo_usual_care"),
    (_facet(331, concept_type="procedure"), "bariatric_surgery"),
    (_facet(330, concept_type="procedure"), "bariatric_surgery"),
    (_facet(332, concept_type="procedure"), "other"),
])
def test_non_drug_comparators(comparator, key):
    p = _place(comparator=comparator)
    assert p.bin is None and p.question[2] == key


# --- which arm is the index drug ----------------------------------------------------------

def test_the_question_is_always_index_drug_versus_comparator():
    p = _place(intervention=(103,), comparator=(102,))       # listed as DPP-4i vs GLP-1 RA
    assert p.question[1:3] == ("A10BJ", "A10BH") and p.index_is_comparator


def test_neither_arm_being_the_index_drug_is_outside_the_question():
    assert _place(intervention=(103,), comparator=(107,)).bin == "outside_question"


def test_both_arms_being_index_drugs_is_a_within_class_comparison():
    assert _place(intervention=(200,), comparator=(201,)).bin == "within_class"
    assert _place(intervention=(203,), comparator=(102,)).bin == "within_class"


def test_a_finding_with_no_comparator_forms_no_question():
    assert _place(comparator=None).bin == "no_comparator"


# --- outcomes ---------------------------------------------------------------------------

def test_a_specific_cancer_joins_its_site_and_is_marked_narrower():
    p = _place(outcome=(303,))
    assert p.question[3:] == ("thyroid", "new") and p.outcome.specific_label.startswith("Medullary")
    assert not p.at_question_level and not p.single_drug


def test_any_cancer():
    assert _place(outcome=(301,)).question[3:] == ("any_cancer", "new")


def test_a_cancer_the_profile_does_not_list_forms_its_own_group():
    p = _place(outcome=(304,))
    assert p.question[3:] == ("concept:304", "new") and "adrenal" in p.outcome.label


def test_a_composite_keeps_its_own_group():
    p = _place(outcome=_facet(301, composite="obesity_associated_cancers"))
    assert p.question[3:] == ("obesity_associated_cancers", "new")


def test_cancer_death_is_a_different_question_from_new_cancer():
    assert _place(outcome=(302, 310)).question[3:] == ("thyroid", "cancer_death")
    assert _place(outcome=_facet(310, composite="cancer_death")).question[3:] == (
        "any_cancer", "cancer_death")


@pytest.mark.parametrize("outcome,bin_name", [
    ((311,), "outside_question"),            # a non-cancer outcome
    ((310,), "outside_question"),            # death from any cause in people without cancer
    ((305,), "benign_or_precursor"),
    ((), "not_coded"),
])
def test_outcomes_that_form_no_question(outcome, bin_name):
    assert _place(outcome=outcome).bin == bin_name


def test_a_negative_control_outcome_is_binned_whatever_it_is_coded_as():
    assert _place(outcome=_facet(302, negative_control=True)).bin == "negative_control"


# --- outcomes after diagnosis -----------------------------------------------------------

BREAST_COHORT = (320, 306)      # people with type 2 diabetes who have breast cancer


@pytest.mark.parametrize("outcome,kind", [
    ((310,), "after_diagnosis:all_cause_death"),
    (_facet(310, composite="cancer_death"), "after_diagnosis:cancer_death"),
    ((310, 306), "after_diagnosis:cancer_death"),
    (_facet(306, label="breast cancer recurrence"), "after_diagnosis:recurrence"),
    (_facet(302, label="second primary thyroid cancer"), "after_diagnosis:other"),
])
def test_in_people_who_have_cancer_the_site_is_theirs_and_kinds_stay_apart(outcome, kind):
    p = _place(population=BREAST_COHORT, outcome=outcome)
    assert p.bin is None and p.question[3:] == ("breast", kind)
    assert p.question[0] == "t2d"


def test_a_non_cancer_outcome_in_people_with_cancer_is_still_outside_the_question():
    assert _place(population=BREAST_COHORT, outcome=(311,)).bin == "outside_question"


def test_an_uncoded_intervention_is_not_coded():
    assert _place(intervention=()).bin == "not_coded"


def test_codes_round_trip_through_the_store(tmp_path):
    codes = _codes(vocabulary_release="athena 2026-01")
    write_codes(tmp_path, codes)
    assert read_codes(tmp_path, "c_1") == codes and read_codes(tmp_path, "c_none") is None


def test_a_concept_under_two_sites_goes_to_the_site_the_profile_lists_first():
    placement = _place(outcome=(342,))
    assert placement.outcome.key == "melanoma"          # not skin, whose concept id is smaller


def test_an_outcome_naming_two_cancers_goes_to_the_site_that_covers_both():
    placement = _place(outcome=(342, 343))              # melanoma and non-melanoma skin cancer
    assert placement.outcome.key == "skin" and placement.outcome.specific is None


def test_an_outcome_naming_cancers_with_no_common_site_is_other_combined_cancers():
    placement = _place(outcome=(306, 302))              # breast and thyroid
    assert placement.outcome.key == "combined" and placement.outcome.specific is None
    assert placement.outcome.label == "Other combined cancers"


def test_an_uncoded_population_is_not_coded_not_mixed_or_other():
    placement = _place(population=CodedFacet(label="Unreadable cohort", status="uncoded"))
    assert placement.population == ("not_coded", "Not coded")
    assert placement.bin is None                        # the finding still forms a question
