"""The fracture profile, and outcome wording that comes from the profile."""
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Claim, Facet, Finding, Study
from living_evidence.tools.synthesis.codes import CodedFacet, StandardCodes, write_codes
from living_evidence.tools.synthesis.grouping import Grouper
from living_evidence.tools.synthesis.profile import load_profile
from living_evidence.tools.synthesis.synthesize import run_synthesis
from living_evidence.tools.synthesis.vocabulary import Concept, InMemoryVocabulary

C = Concept
CONCEPTS = [
    C(1, "ATC", "A10", "DRUGS USED IN DIABETES", "ATC 2nd"),
    C(2, "ATC", "A10B", "BLOOD GLUCOSE LOWERING DRUGS, EXCL. INSULINS", "ATC 3rd"),
    C(3, "ATC", "A10BJ", "GLP-1 analogues", "ATC 4th"),
    C(4, "ATC", "A10BH", "DPP-4 inhibitors", "ATC 4th"),
    C(10, "SNOMED", "125605004", "Fracture of bone"),
    C(11, "SNOMED", "71620000", "Fracture of femur"),
    C(12, "SNOMED", "263225007", "Fracture of proximal end of femur"),
    C(13, "SNOMED", "5913000", "Fracture of neck of femur"),
    C(14, "SNOMED", "50448004", "Fracture of vertebral column"),
    C(15, "SNOMED", "443165006", "Osteoporotic fracture"),
    C(20, "SNOMED", "1912002", "Fall"),
    C(21, "SNOMED", "64859006", "Osteoporosis"),
    C(30, "SNOMED", "419620001", "Death"),
    C(40, "SNOMED", "44054006", "Type 2 diabetes mellitus"),
    C(41, "SNOMED", "414916001", "Obesity"),
]
PARENTS = {2: [1], 3: [2], 4: [2], 11: [10], 12: [11], 13: [12], 14: [10], 15: [10]}
VOCAB = InMemoryVocabulary(CONCEPTS, PARENTS)
PROFILE = load_profile("diabetes-drugs-fracture")


def _codes(outcome, population=(40,), outcome_label="o"):
    def facet(ids, label="x"):
        return CodedFacet(label=label, concept_ids=list(ids), status="coded")
    return StandardCodes(claim_id="c_1", study_id="s_1", population=facet(population),
                         intervention=facet((3,)), comparator=facet((4,)),
                         outcome=facet(outcome, outcome_label))


def test_the_fracture_profile_ships_and_names_fracture_outcomes():
    assert PROFILE.name == "diabetes-drugs-fracture"
    assert PROFILE.index.classes == ["A10BJ", "tirzepatide"]
    assert [s.key for s in PROFILE.outcomes.sites][:3] == ["hip", "femur", "vertebral"]
    assert PROFILE.outcomes.type_labels["new"] == "new fracture"
    assert PROFILE.outcomes.near_scope_label == "Falls, osteoporosis or low bone density"


def test_a_hip_fracture_is_a_new_fracture_at_the_hip():
    placement = Grouper(PROFILE, VOCAB).place(_codes((13,)))
    assert placement.bin is None
    assert (placement.outcome.key, placement.outcome.type) == ("hip", "new")
    assert placement.outcome.specific_label == "Fracture of neck of femur"


def test_a_fall_is_a_related_outcome_not_a_question():
    assert Grouper(PROFILE, VOCAB).place(_codes((20,))).bin == "benign_or_precursor"


def test_outcomes_in_people_with_a_fracture_are_after_the_fracture():
    placement = Grouper(PROFILE, VOCAB).place(_codes((30,), population=(13,)))
    assert placement.outcome.type == "after_diagnosis:all_cause_death"


def test_the_synthesis_uses_the_profiles_own_wording(tmp_path):
    store = tmp_path / "store"
    (store / "studies").mkdir(parents=True)
    (store / "claims").mkdir()
    write_node(Study(study_id="s_1", venue_type="peer-reviewed-journal", title="T"),
               store / "studies" / "s_1.json")
    claim = Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                  population=Facet(label="x"), intervention=Facet(label="x"),
                  comparator=Facet(label="x"), outcome=Facet(label="o"),
                  finding=Finding(effect="HR", value=0.9, ci=[0.8, 1.0]))
    write_node(claim, store / "claims" / "c_1.json")
    write_codes(store, _codes((12,)))
    result = run_synthesis(store, PROFILE, VOCAB)
    assert result["labels"]["outcome_type"]["new"] == "new fracture"
    assert result["labels"]["outcome_type"]["after_diagnosis:other"] == "after a fracture: other outcomes"
    assert result["labels"]["bins"]["benign_or_precursor"] == "Falls, osteoporosis or low bone density"
    assert result["questions"][0]["label"].endswith("Hip (new fracture)")


def test_fractures_at_several_sites_with_no_common_site_are_other_combined_fractures():
    placement = Grouper(PROFILE, VOCAB).place(_codes((13, 14)))    # hip and vertebral
    assert (placement.outcome.key, placement.outcome.label) == ("combined", "Other combined fractures")


def test_the_cancer_profile_keeps_its_wording(tmp_path):
    cancer = load_profile()
    assert cancer.outcomes.type_labels == {} and cancer.outcomes.near_scope_label is None
