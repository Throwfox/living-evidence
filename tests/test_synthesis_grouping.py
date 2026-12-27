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


# --- which drug an index arm is about -----------------------------------------------------

@pytest.mark.parametrize("arm,exposure", [
    (_facet(200, concept_type="drug"), "single"),
    (_facet(110), "single"),                                    # by its ATC code
    (_facet(203, concept_type="drug"), "single"),               # tirzepatide, its own class
    (_facet(102, concept_type="drug_class"), "unspecified"),
    (_facet(200, 201, concept_type="drug_class"), "several"),
    (_facet(102, 200, 201, concept_type="drug_class"), "several"),
    (_facet(200, 203, concept_type="composite"), "several"),    # semaglutide or tirzepatide
    (_facet(102, 203, concept_type="composite"), "unspecified"),
    (_facet(110, 200, concept_type="drug"), "single"),          # one drug, coded twice
    (_facet(102, 205, concept_type="composite"), "with_other"), # with metformin
    (_facet(200, 205, concept_type="composite"), "with_other"),
])
def test_which_drug_an_index_arm_is_about(arm, exposure):
    assert _place(intervention=arm).intervention.exposure == exposure


def test_a_drug_named_with_its_class_is_that_drug():
    """"Semaglutide (GLP-1 receptor agonist)" is coded as both."""
    p = _place(intervention=_facet(102, 200, label="Semaglutide (GLP-1 receptor agonist)",
                                   concept_type="drug"))
    assert p.intervention.exposure == "single" and p.intervention.specific == "semaglutide"
    assert p.question[1] == "A10BJ" and p.single_drug and not p.at_question_level


def test_a_class_that_mentions_one_of_its_drugs_is_not_that_drug():
    p = _place(intervention=_facet(102, 201, concept_type="drug_class",
                                   label="First-generation GLP-1 RAs (primarily liraglutide)"))
    assert p.intervention.exposure == "unspecified" and p.intervention.specific is None
    assert p.at_question_level


def test_a_comparator_has_no_exposure():
    assert _place().comparator.exposure is None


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


# --- outcomes that combine cancer with something else ------------------------------------

EXTRA = [
    C(350, "SNOMED", "93870000", "Malignant neoplasm of liver"),
    C(351, "SNOMED", "HCC", "Liver cell carcinoma"),
    C(352, "SNOMED", "CIRR", "Cirrhosis of liver"),
    C(353, "SNOMED", "LTX", "Transplantation of liver"),
    C(354, "SNOMED", "32485007", "Hospital admission"),
    C(355, "SNOMED", "LIVD", "Disease of liver"),
    C(356, "SNOMED", "109355002", "Carcinoma in situ"),
    C(357, "SNOMED", "CISB", "Carcinoma in situ of breast"),
    C(358, "SNOMED", "BENT", "Benign neoplasm of thyroid gland"),
    C(359, "SNOMED", "363443007", "Malignant neoplasm of ovary"),
]
WIDER = Grouper(load_profile(), InMemoryVocabulary(
    CONCEPTS + EXTRA, {**PARENTS, 350: [301], 351: [350], 356: [300], 357: [356], 358: [300],
                       359: [301]}))
HCC, CIRRHOSIS, TRANSPLANT, DEATH = 351, 352, 353, 310


def _outcome(*ids, label, population=(320,), **kw):
    return WIDER.place(_codes(population=population, outcome=_facet(*ids, label=label, **kw)))


@pytest.mark.parametrize("ids,label", [
    ((HCC, CIRRHOSIS), "Composite of cirrhosis or hepatocellular carcinoma"),
    ((HCC, TRANSPLANT, CIRRHOSIS), "Major adverse liver outcomes (decompensated cirrhosis, "
                                   "hepatocellular carcinoma, and liver transplantation)"),
    # Coded as the cancer alone although the wording names the cirrhosis as well.
    ((HCC,), "Cirrhosis or hepatocellular carcinoma (composite)"),
    # Codes that name another disease, and wording that does not name the cancer at all.
    ((HCC, CIRRHOSIS), "Serious liver events"),
])
def test_cancer_combined_with_another_disease_is_its_own_question(ids, label):
    p = _outcome(*ids, label=label)
    assert p.question[3:] == ("composite:liver", "composite")
    assert p.outcome.label == "Composite outcome including liver cancer"
    assert p.at_question_level


@pytest.mark.parametrize("ids,label,site", [
    ((HCC,), "Hepatocellular carcinoma", "liver"),
    ((HCC, CIRRHOSIS), "Hepatocellular carcinoma in cirrhosis", "liver"),    # one outcome, not two
    ((301, 354), "Hospitalization for any cancer", "any_cancer"),            # where it was recorded
    ((306, 357), "Breast cancer (malignant and in situ carcinoma)", "breast"),
    ((HCC,), "Hepatocellular carcinoma, excluding people with cirrhosis or transplantation", "liver"),
])
def test_wording_around_one_cancer_does_not_make_it_a_combined_outcome(ids, label, site):
    p = _outcome(*ids, label=label)
    assert p.question[3:] == (site, "new")


@pytest.mark.parametrize("ids", [(302, 358), (302,)])
def test_benign_and_malignant_tumours_together_are_not_counted_as_cancer(ids):
    p = _outcome(*ids, label="Incident thyroid tumor (malignant and benign)")
    assert p.question[3:] == ("benign_or_malignant:thyroid", "benign_or_malignant")
    assert p.outcome.label == "Tumours, benign or malignant, including thyroid cancer"


def test_a_group_made_only_of_cancers_stays_a_cancer_group():
    assert _outcome(302, 306, label="Thyroid or breast cancer").question[3:] == ("combined", "new")
    assert _outcome(301, label="Obesity-related cancers (breast, colorectal, or ovarian)",
                    composite="obesity_associated_cancers").question[3] == "obesity_associated_cancers"


# --- death -------------------------------------------------------------------------------

@pytest.mark.parametrize("ids,label", [
    ((301, DEATH), "Composite endpoint of cancer diagnosis or death, whichever occurred first"),
    ((301, DEATH), "Death or cancer (composite outcome)"),
    ((301, DEATH, 354), "Hospitalization and/or death from any cancer"),
])
def test_cancer_or_death_is_a_combined_outcome_not_cancer_death(ids, label):
    assert _outcome(*ids, label=label).question[3:] == ("composite:any_cancer", "composite")


def test_death_from_several_causes_is_not_cancer_death():
    p = _outcome(355, HCC, CIRRHOSIS, DEATH,
                 label="Liver-related death (cirrhosis, hepatic failure, or hepatocellular carcinoma)")
    assert p.question[3:] == ("composite:liver", "composite_death")


def test_death_from_the_cancer_is_still_cancer_death():
    assert _outcome(HCC, DEATH, label="Death from liver cancer").question[3:] == ("liver", "cancer_death")
    assert _outcome(HCC, DEATH, label="Liver cancer mortality").question[3:] == ("liver", "cancer_death")


LIVER_COHORT = (320, HCC)


@pytest.mark.parametrize("ids,label,kind", [
    ((HCC, DEATH), "All-cause mortality following HCC diagnosis", "all_cause_death"),
    ((HCC, DEATH), "Mortality in liver cancer", "all_cause_death"),
    ((HCC, DEATH), "Liver cancer-specific mortality", "cancer_death"),
    ((DEATH,), "Disease progression or death from any cause (progression-free survival)",
     "progression_or_death"),
    ((HCC, DEATH), "Progression-free survival", "progression_or_death"),
])
def test_deaths_after_a_diagnosis_are_kept_apart(ids, label, kind):
    p = _outcome(*ids, label=label, population=LIVER_COHORT)
    assert p.question[3:] == ("liver", f"after_diagnosis:{kind}")


def test_a_non_cancer_composite_with_death_in_people_with_cancer_is_outside_the_question():
    p = _outcome(311, DEATH, label="Major cardiovascular events (heart failure, all-cause death)",
                 population=LIVER_COHORT)
    assert p.bin == "outside_question"


# --- cancers filed under the wrong cancer --------------------------------------------------

@pytest.mark.parametrize("ids,label,composite,key", [
    ((301,), "Any incident malignancy (excluding non-melanoma skin cancers)",
     "non_melanoma_skin_cancer", "any_cancer"),
    ((301,), "Incident head and neck carcinoma", None, "head_neck"),
    ((301,), "Non-liver cancer (incidence)", None, "any_cancer_except_liver"),
    ((301,), "Obesity-nonrelated cancers", None, "cancers_not_obesity_related"),
    ((301,), "Incident other cancers", None, "other_cancers"),
    ((359,), "Composite gynecologic cancer (endometrial and ovarian cancer)", None,
     "gynecologic_cancers"),
])
def test_wording_decides_where_the_code_is_wider_or_narrower_than_the_outcome(
        ids, label, composite, key):
    assert _outcome(*ids, label=label, composite=composite).question[3:] == (key, "new")


# --- a cohort coded with the cancer it was followed for --------------------------------------

def test_a_cohort_coded_with_its_own_outcome_is_still_a_study_of_new_cancer():
    # "no history of prostate cancer", or a case-control study's cases.
    p = _outcome(302, label="Incident thyroid cancer", population=(320, 302))
    assert p.question == ("t2d", "A10BJ", "A10BH", "thyroid", "new")


def test_a_recurrence_or_second_cancer_is_still_after_diagnosis():
    assert _outcome(302, label="Recurrence of thyroid cancer", population=(320, 302)
                    ).question[4] == "after_diagnosis:recurrence"
    assert _outcome(302, label="Second primary thyroid cancer", population=(320, 302)
                    ).question[4] == "after_diagnosis:other"


# --- a population that names no condition -----------------------------------------------------

def _unnamed(label="Adults who were new users of GLP-1 receptor agonists or DPP4 inhibitors"):
    return CodedFacet(label=label, status="uncoded", coder_status="unspecified")


def _place_population(facet, quote=None, outcome=(302,)):
    return WIDER.place(_codes(population=facet, outcome=outcome), eligibility=quote)


def test_starting_a_diabetes_drug_stands_for_type_2_diabetes_and_is_marked():
    p = _place_population(_unnamed())
    assert p.population == ("t2d", "Type 2 diabetes") and p.population_basis == "drugs"


def test_the_studys_own_eligibility_text_comes_first():
    p = _place_population(_unnamed("Adults enrolled in a health plan"),
                          "Adults with obesity enrolled in a US health plan")
    assert p.population[0] == "obesity" and p.population_basis == "eligibility"


@pytest.mark.parametrize("label,quote", [
    ("Adults who started GLP-1 receptor agonists", None),               # could be for obesity
    ("Participants in phase 2 and 3 trials of liraglutide",
     "trials of liraglutide (in type 2 diabetes and weight management)"),   # names two groups
    ("Adults in a health plan", "Adults in a health plan without type 2 diabetes"),
])
def test_a_population_that_cannot_be_settled_stays_not_coded(label, quote):
    p = _place_population(_unnamed(label), quote)
    assert p.population[0] == "not_coded" and p.population_basis is None


def test_a_population_the_models_failed_on_is_not_filled_in():
    failed = _unnamed().model_copy(update={"coder_status": "failed"})
    assert _place_population(failed).population[0] == "not_coded"


def test_a_cohort_coded_only_with_its_outcome_takes_the_studys_population():
    facet = _facet(302, label="US patients who initiated an antidiabetic drug", source="study")
    p = _place_population(facet)
    assert p.question == ("t2d", "A10BJ", "A10BH", "thyroid", "new")
    assert p.population_basis == "drugs"


def test_a_cancer_the_hierarchy_leaves_outside_its_site_is_listed_as_a_narrower_part_of_it():
    # SNOMED does not place "Non-metastatic prostate cancer" under malignant tumours.
    vocabulary = InMemoryVocabulary(CONCEPTS + [
        C(360, "SNOMED", "399068003", "Malignant neoplasm of prostate"),
        C(361, "SNOMED", "461511000124101", "Non-metastatic prostate cancer")], {**PARENTS, 360: [301]})
    p = Grouper(load_profile(), vocabulary).place(_codes(outcome=(361,)))
    assert p.question[3:] == ("prostate", "new")
    assert p.outcome.specific == 361 and not p.at_question_level
