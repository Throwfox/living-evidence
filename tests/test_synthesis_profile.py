"""The grouping profile and the vocabulary interface it is resolved against."""
from living_evidence.tools.synthesis.profile import load_profile, resolve
from living_evidence.tools.synthesis.vocabulary import (
    Concept, InMemoryVocabulary, is_under, nearest,
)

CANCER = Concept(1, "SNOMED", "363346000", "Malignant neoplastic disease")
THYROID = Concept(2, "SNOMED", "363478007", "Malignant tumor of thyroid gland")
MEDULLARY = Concept(3, "SNOMED", "999", "Medullary thyroid carcinoma")
T2D = Concept(4, "SNOMED", "44054006", "Type 2 diabetes mellitus")
VOCAB = InMemoryVocabulary([CANCER, THYROID, MEDULLARY, T2D], parents={3: [2], 2: [1]})


def test_ancestors_include_the_concept_itself_and_count_steps():
    assert VOCAB.ancestors(3) == {3: 0, 2: 1, 1: 2}
    assert VOCAB.ancestors(4) == {4: 0}
    assert VOCAB.ancestors(12345) == {12345: 0}          # unknown concept: nothing above it


def test_lookup_by_id_and_by_code():
    assert VOCAB.concept(2) is THYROID and VOCAB.concept(99) is None
    assert VOCAB.by_code("SNOMED", "363478007") is THYROID
    assert VOCAB.by_code("SNOMED", "000") is None


def test_under_and_nearest_anchor():
    assert is_under(VOCAB, 3, [1]) and is_under(VOCAB, 1, [1]) and not is_under(VOCAB, 4, [1])
    assert nearest(VOCAB, 3, [1, 2]) == 2 and nearest(VOCAB, 4, [1, 2]) is None


def test_the_shipped_profile_loads_with_the_owners_lists():
    profile = load_profile()
    assert profile.name == "diabetes-drugs-cancer"
    assert [g.key for g in profile.populations] == ["t2d", "obesity", "prediabetes"]
    assert profile.population_other.label == "Mixed or other"
    assert profile.drugs.atc_level == 4 and profile.drugs.collapse == ["A10A"]
    assert [d.key for d in profile.drugs.own_class] == ["tirzepatide"]
    assert profile.drugs.rollups[0].members == ["A10BJ", "tirzepatide"]
    assert [g.key for g in profile.non_drug_comparators] == [
        "non_use", "placebo_usual_care", "bariatric_surgery"]
    assert profile.index.classes == ["A10BJ", "tirzepatide"]
    assert {"thyroid", "pancreas", "colorectal", "breast"} <= {s.key for s in profile.outcomes.sites}
    composites = {c.key: c for c in profile.outcomes.composites}
    assert composites["obesity_associated_cancers"].per_study["40427123"].startswith("women only")
    assert composites["obesity_associated_cancers"].reviewed is False
    assert composites["cancer_death"].kind == "cancer_death"


def test_site_keys_are_unique():
    keys = [s.key for s in load_profile().outcomes.sites]
    assert len(keys) == len(set(keys))


def test_references_resolve_to_concept_ids_and_missing_ones_are_reported():
    profile = load_profile()
    assert resolve(VOCAB, profile.outcomes.scope) == [1]
    missing = profile.unresolved(VOCAB)
    assert any("Obesity" in item for item in missing)             # not in this tiny vocabulary
    assert not any("363478007" in item for item in missing)       # thyroid is


def test_a_profile_can_be_loaded_from_a_path(tmp_path):
    source = load_profile()
    path = tmp_path / "mine.json"
    path.write_text(source.model_dump_json(), encoding="utf-8")
    assert load_profile(path).name == "diabetes-drugs-cancer"
