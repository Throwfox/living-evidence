"""The synthesis step end to end on a small store with a synthetic vocabulary."""
import json

import pytest

from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import (
    Claim, EstimateAttributes, Facet, Finding, RWEMethods, Study,
)
from living_evidence.tools.synthesis.codes import (
    CodedFacet, StandardCodes, read_codes, write_codes,
)
from living_evidence.tools.synthesis.labels import (
    EstimateLabel, LabelSource, StudyDesignLabel, inputs_sha256, label_inputs, write_label,
    write_study_label,
)
from living_evidence.tools.synthesis.profile import load_profile
from living_evidence.tools.synthesis.synthesize import run_synthesis
from tests.test_synthesis_grouping import CONCEPTS, PARENTS
from living_evidence.tools.synthesis.vocabulary import InMemoryVocabulary

VOCAB = InMemoryVocabulary(CONCEPTS, PARENTS)
T2D, GLP1, DPP4, SEMA, THYROID, HF = 320, 102, 103, 200, 302, 311
SOURCE = LabelSource(models=["a", "b"], agreement="agreed", prompt_version="estimate-label-v1")


class _Store:
    def __init__(self, root):
        self.root = root
        for name in ("studies", "claims"):
            (root / name).mkdir(parents=True)
        self.claims_by_study = {}

    def study(self, study_id, **kw):
        write_node(Study(study_id=study_id, venue_type="peer-reviewed-journal",
                         title=f"Title of {study_id}", year=2025,
                         identifiers={"pmid": study_id[2:]}, **kw),
                   self.root / "studies" / f"{study_id}.json")

    def finding(self, claim_id, study_id, *, intervention=(GLP1, "GLP-1 RA use"),
                comparator=(DPP4, "DPP-4 inhibitor users"), outcome=(THYROID,), value=0.8,
                ci=(0.6, 0.95), effect="HR", stated=None, label=None, words=None,
                source="TriNetX", outcome_label="thyroid cancer"):
        finding = (Finding(effect=effect, value=value, ci=list(ci) if ci else None, quote="q")
                   if value is not None else Finding(direction=words or "no association"))
        claim = Claim(
            claim_id=claim_id, study_id=study_id, frame="PICO",
            population=Facet(label="Adults with type 2 diabetes"),
            intervention=Facet(label=intervention[1]),
            comparator=Facet(label=comparator[1]) if comparator else None,
            outcome=Facet(label=outcome_label), finding=finding,
            estimate_attributes=EstimateAttributes(comparison_direction=stated),
            rwe=RWEMethods(data_source_name=source))
        write_node(claim, self.root / "claims" / f"{claim_id}.json")
        write_codes(self.root, StandardCodes(
            claim_id=claim_id, study_id=study_id,
            population=CodedFacet(label="Adults with type 2 diabetes", concept_ids=[T2D],
                                  status="coded"),
            intervention=CodedFacet(label=intervention[1], concept_ids=[intervention[0]],
                                    status="coded"),
            comparator=(CodedFacet(label=comparator[1], concept_ids=[comparator[0]],
                                   status="coded") if comparator else None),
            outcome=CodedFacet(label=outcome_label, concept_ids=list(outcome), status="coded")))
        if label is not None:
            write_label(self.root, EstimateLabel(
                claim_id=claim_id, study_id=study_id, source=SOURCE,
                inputs_sha256=inputs_sha256(label_inputs(claim)),
                **{"analysis_type": "main", "adjustment": "fully_adjusted",
                   "population_scope": "whole", "orientation": "as_listed", **label}))


@pytest.fixture
def store(tmp_path):
    s = _Store(tmp_path / "store")
    for study_id in ("s_1", "s_2", "s_3", "s_4"):
        s.study(study_id)
    # s_1: a main and a sensitivity estimate for the same question.
    s.finding("c_main", "s_1", value=0.80, ci=(0.60, 0.95), label={})
    s.finding("c_sens", "s_1", value=0.70, ci=(0.50, 0.90), label={"analysis_type": "sensitivity"})
    # s_2: arms listed the other way round, and said so.
    s.finding("c_rev", "s_2", intervention=(DPP4, "DPP-4 inhibitor users"),
              comparator=(GLP1, "GLP-1 RA use"), value=1.25, ci=(1.00, 2.00),
              stated="DPP-4 inhibitors vs GLP-1 RA", label={})
    # s_3: one finding states its comparison, the other does not.
    s.finding("c_stated", "s_3", outcome=(HF,), stated="GLP-1 RA vs DPP-4 inhibitors",
              label={"orientation": "unclear"})
    s.finding("c_silent", "s_3", value=0.90, ci=(0.70, 1.10), label={"orientation": "unclear"})
    write_study_label(s.root, StudyDesignLabel(
        study_id="s_3", stated_references={"DPP-4 inhibitor users": 1}))
    # s_4: only a single-drug estimate, a risk difference and a finding in words.
    s.finding("c_sema", "s_4", intervention=(SEMA, "semaglutide"), value=0.60, ci=(0.40, 0.90),
              stated="semaglutide vs DPP-4 inhibitors", label={})
    s.finding("c_rd", "s_4", effect="RD", value=-0.4, ci=None, label={})
    s.finding("c_words", "s_4", value=None, words="lower risk")
    return s


def _question(result, outcome="thyroid", level=None):
    questions = result["levels"][level] if level else result["questions"]
    return next(q for q in questions if q["key"]["outcome"] == outcome)


def _pick(row, family="HR"):
    return next((p for p in row["picks"] if p["family"] == family), None)


def test_one_question_gathers_the_studies_that_address_it(store):
    result = run_synthesis(store.root, load_profile(), VOCAB)
    q = _question(result)
    assert q["key"] == {"population": "t2d", "index_class": "A10BJ", "comparator_class": "A10BH",
                        "outcome": "thyroid", "outcome_type": "new"}
    assert [s["study_id"] for s in q["studies"]] == ["s_1", "s_2", "s_3", "s_4"]
    assert q["n_studies"] == 4 and q["n_with_ratio"] == 4
    assert "GLP-1" in q["label"] and "Thyroid cancer" in q["label"]


def test_the_main_analysis_is_picked_and_the_rule_is_recorded(store):
    study = _question(run_synthesis(store.root, load_profile(), VOCAB))["studies"][0]
    pick = _pick(study)
    assert pick["primary"] == "c_main" and pick["decided_by"] == "analysis_type"
    assert pick["secondary"] == ["c_sens"] and study["data_source"] == "TriNetX"


def test_a_reversed_estimate_is_shown_as_index_versus_comparator(store):
    result = run_synthesis(store.root, load_profile(), VOCAB)
    estimate = result["estimates"]["c_rev"]
    assert estimate["inverted"] is True and estimate["direction_source"] == "wording"
    assert estimate["value"] == pytest.approx(0.8)
    assert estimate["interval"] == pytest.approx([0.5, 1.0])
    assert estimate["reported"] == {"effect": "HR", "value": 1.25, "interval": [1.0, 2.0]}


def test_a_silent_finding_takes_its_direction_from_the_study_design(store):
    result = run_synthesis(store.root, load_profile(), VOCAB)
    estimate = result["estimates"]["c_silent"]
    assert estimate["direction_source"] == "from_study_design" and estimate["inverted"] is False
    assert _pick(_question(result)["studies"][2])["primary"] == "c_silent"


def test_a_single_drug_pick_is_marked(store):
    study = _question(run_synthesis(store.root, load_profile(), VOCAB))["studies"][3]
    pick = _pick(study)
    assert pick["primary"] == "c_sema" and pick["single_drug_estimate"] is True
    assert study["other_measures"] == ["c_rd"] and study["in_words"] == ["c_words"]


def test_findings_outside_the_question_are_binned_not_grouped(store):
    result = run_synthesis(store.root, load_profile(), VOCAB)
    assert result["bins"]["outside_question"] == ["c_stated"]
    assert all(q["key"]["outcome"] != "concept:311" for q in result["questions"])


def test_a_study_with_no_usable_ratio_is_still_listed_and_counted(store):
    s = store
    s.study("s_5")
    s.finding("c_only_words", "s_5", value=None, words="no association")
    q = _question(run_synthesis(s.root, load_profile(), VOCAB))
    last = q["studies"][-1]
    assert last["study_id"] == "s_5" and last["picks"] == []
    assert q["n_studies"] == 5 and q["n_with_ratio"] == 4


def test_an_estimate_of_unknown_direction_is_left_out_of_the_comparison(store):
    s = store
    s.study("s_6")
    s.finding("c_unknown", "s_6", label={"orientation": "unclear"})
    result = run_synthesis(s.root, load_profile(), VOCAB)
    assert result["estimates"]["c_unknown"]["direction_source"] == "unknown"
    assert "c_unknown" in result["bins"]["direction_unknown"]
    study = _question(result)["studies"][-1]
    assert study["study_id"] == "s_6" and study["picks"] == []


def test_a_claim_without_codes_is_not_coded(store):
    s = store
    (s.root / "standard_codes" / "c_main.json").unlink()
    result = run_synthesis(s.root, load_profile(), VOCAB)
    assert "c_main" in result["bins"]["not_coded"]


def test_the_result_is_written_to_the_store_and_counts_are_reported(store):
    result = run_synthesis(store.root, load_profile(), VOCAB)
    on_disk = json.loads((store.root / "synthesis" / "synthesis.json").read_text(encoding="utf-8"))
    assert on_disk["questions"] == result["questions"]
    counts = result["counts"]
    assert counts["questions"] == 1 and counts["multi_study_questions"] == 1
    assert counts["findings"] == 8 and counts["in_questions"] == 7


def test_running_twice_gives_the_same_result(store):
    first = run_synthesis(store.root, load_profile(), VOCAB)
    second = run_synthesis(store.root, load_profile(), VOCAB)
    assert first["questions"] == second["questions"] and first["bins"] == second["bins"]


def test_each_ratio_type_has_its_own_pick_and_count(tmp_path):
    s = _Store(tmp_path / "store")
    for study_id in ("s_b", "s_c"):
        s.study(study_id)
    # s_b: an OR from the main analysis and an HR from a subgroup.
    s.finding("c_or", "s_b", effect="OR", value=0.50, ci=(0.30, 0.80), label={})
    s.finding("c_hr_sub", "s_b", value=0.90, ci=(0.70, 1.10), label={"analysis_type": "subgroup"})
    s.finding("c_hr", "s_c", value=1.10, ci=(0.90, 1.30), label={})
    result = run_synthesis(s.root, load_profile(), VOCAB)
    q = _question(result)
    s_b, s_c = q["studies"]
    assert [(p["family"], p["primary"]) for p in s_b["picks"]] == [("HR", "c_hr_sub"), ("OR", "c_or")]
    assert [(p["family"], p["primary"]) for p in s_c["picks"]] == [("HR", "c_hr")]
    assert q["by_family"] == {"HR": 2, "OR": 1} and q["n_with_ratio"] == 2
    assert result["counts"]["questions_with_two_ratios"] == 1


def test_two_studies_with_different_ratio_types_are_not_comparable(tmp_path):
    s = _Store(tmp_path / "store")
    for study_id in ("s_b", "s_c"):
        s.study(study_id)
    s.finding("c_or", "s_b", effect="OR", value=0.50, ci=(0.30, 0.80), label={})
    s.finding("c_hr", "s_c", value=1.10, ci=(0.90, 1.30), label={})
    result = run_synthesis(s.root, load_profile(), VOCAB)
    assert _question(result)["by_family"] == {"HR": 1, "OR": 1}
    assert result["counts"]["questions_with_two_ratios"] == 0
    assert result["counts"]["multi_study_questions"] == 0      # two studies, nothing to compare


def test_a_label_made_for_other_fields_is_not_used(store):
    # The finding was labelled when it read the other way round; it has since changed.
    from living_evidence.tools.synthesis.labels import read_label
    stale = read_label(store.root, "c_silent").model_copy(update={
        "orientation": "reversed", "inputs_sha256": "made-for-an-earlier-version"})
    write_label(store.root, stale)
    result = run_synthesis(store.root, load_profile(), VOCAB)
    estimate = result["estimates"]["c_silent"]
    assert estimate["analysis"] is None and estimate["inverted"] is not True
    assert result["counts"]["stale_labels"] == 1


def test_codes_made_for_other_labels_are_not_used(store):
    from living_evidence.tools.synthesis.codes import read_codes
    codes = read_codes(store.root, "c_main")
    write_codes(store.root, codes.model_copy(update={
        "outcome": codes.outcome.model_copy(update={"label": "breast cancer"})}))
    result = run_synthesis(store.root, load_profile(), VOCAB)
    assert "c_main" in result["bins"]["not_coded"]
    assert result["counts"]["stale_codes"] == 1


def test_single_drugs_form_their_own_questions_at_the_drug_level(store):
    result = run_synthesis(store.root, load_profile(), VOCAB)
    by_drug = [q for q in result["levels"]["drug|group"] if q["key"]["outcome"] == "thyroid"]
    assert sorted(q["key"]["index_class"] for q in by_drug) == ["drug:semaglutide", "unspecified:index"]
    sema = next(q for q in by_drug if q["key"]["index_class"] == "drug:semaglutide")
    assert [row["study_id"] for row in sema["studies"]] == ["s_4"]
    assert _pick(sema["studies"][0])["single_drug_estimate"] is False
    assert result["labels"]["class"]["drug:semaglutide"] == "semaglutide"
    assert result["levels"]["class|group"] == result["questions"]


def test_findings_not_about_one_drug_are_kept_apart_at_the_drug_level(tmp_path):
    s = _Store(tmp_path / "store")
    arms = {"c_class": ([GLP1], "GLP-1 RA use"),
            "c_two": ([SEMA, 201], "semaglutide or liraglutide"),
            "c_tirz": ([SEMA, 203], "semaglutide or tirzepatide"),
            "c_both": ([GLP1, 205], "GLP-1 RA with metformin"),
            "c_one": ([SEMA], "semaglutide"), "c_tz": ([203], "tirzepatide")}
    for n, (claim_id, (ids, label)) in enumerate(arms.items()):
        s.study(f"s_{n}")
        s.finding(claim_id, f"s_{n}", intervention=(ids[0], label), label={})
        codes = read_codes(s.root, claim_id).model_copy(deep=True)
        codes.intervention.concept_ids = ids
        write_codes(s.root, codes)
    result = run_synthesis(s.root, load_profile(), VOCAB)
    found = {q["key"]["index_class"]: sorted(
        p["primary"] for row in q["studies"] for p in row["picks"])
        for q in result["levels"]["drug|group"]}
    assert found == {"unspecified:index": ["c_class"], "several:index": ["c_tirz", "c_two"],
                     "A10BA+A10BJ": ["c_both"], "drug:semaglutide": ["c_one"],
                     "tirzepatide": ["c_tz"]}
    names = result["labels"]["class"]
    assert names["unspecified:index"] == "GLP-1 RA, drug not specified"
    assert names["several:index"] == "Several GLP-1 RAs combined"
    # The class view still has one question per class.
    assert {q["key"]["index_class"] for q in result["questions"]} == {
        "A10BJ", "A10BJ+tirzepatide", "A10BA+A10BJ", "tirzepatide"}


def test_a_pick_for_a_narrower_outcome_is_marked_and_has_its_own_question(tmp_path):
    s = _Store(tmp_path / "store")
    s.study("s_m")
    s.finding("c_mtc", "s_m", outcome=(303,), outcome_label="medullary thyroid carcinoma",
              value=0.7, ci=(0.5, 0.9), label={})
    result = run_synthesis(s.root, load_profile(), VOCAB)
    pick = _pick(_question(result)["studies"][0])
    assert pick["narrower_outcome"] == "Medullary thyroid carcinoma"
    specific = _question(result, outcome="concept:303", level="class|specific")
    assert _pick(specific["studies"][0])["narrower_outcome"] is None
    assert result["labels"]["outcome"]["concept:303"] == "Medullary thyroid carcinoma"


def test_one_comparison_reported_both_ways_ends_up_one_way_round(tmp_path):
    """Review focus 1, through the whole step: a study reports the same comparison in
    both orders in different findings, and both come out as GLP-1 RA vs DPP-4i."""
    s = _Store(tmp_path / "store")
    s.study("s_1")
    s.finding("c_fwd", "s_1", value=0.80, ci=(0.60, 0.95), stated="GLP-1 RA vs DPP-4 inhibitors",
              label={})
    s.finding("c_back", "s_1", intervention=(DPP4, "DPP-4 inhibitor users"),
              comparator=(GLP1, "GLP-1 RA use"), value=1.25, ci=(1.05, 1.67),
              stated="DPP-4 inhibitors vs GLP-1 RA", label={"analysis_type": "sensitivity"})
    result = run_synthesis(s.root, load_profile(), VOCAB)
    assert result["estimates"]["c_back"]["value"] == pytest.approx(0.8)
    assert result["estimates"]["c_back"]["interval"] == pytest.approx([1 / 1.67, 1 / 1.05])
    pick = _pick(_question(result)["studies"][0])
    assert pick["primary"] == "c_fwd" and pick["secondary"] == ["c_back"]


@pytest.mark.parametrize("value", [0.0, -0.4])
def test_a_ratio_of_zero_or_below_is_an_invalid_value_not_an_unknown_direction(store, value):
    s = store
    s.study("s_7")
    s.finding("c_bad", "s_7", value=value, ci=(0.5, 0.9), stated="GLP-1 RA vs DPP-4 inhibitors",
              label={})
    result = run_synthesis(s.root, load_profile(), VOCAB)
    assert "c_bad" in result["bins"]["invalid_value"]
    assert "c_bad" not in result["bins"]["direction_unknown"]
    row = _question(result)["studies"][-1]
    assert row["invalid_value"] == ["c_bad"] and row["direction_unknown"] == []
    assert result["counts"]["binned"]["invalid_value"] == 1


def test_nothing_coded_stops_the_synthesis_with_a_clear_message(tmp_path):
    from living_evidence.tools.synthesis.synthesize import NothingCoded
    s = _Store(tmp_path / "store")
    s.study("s_1")
    s.finding("c_1", "s_1", label={})
    for path in (s.root / "standard_codes").glob("*.json"):
        path.unlink()
    with pytest.raises(NothingCoded, match="run `standardize-terms` first"):
        run_synthesis(s.root, load_profile(), VOCAB)
    assert not (s.root / "synthesis" / "synthesis.json").exists()


def _several(tmp_path, *others):
    """One study with two comparisons; `c_quiet` (GLP-1 RA vs DPP-4) does not say which way round it is."""
    s = _Store(tmp_path / "store")
    s.study("s_1")
    s.finding("c_quiet", "s_1", value=0.9, ci=(0.8, 1.1), label={"orientation": "unclear"})
    for n, given in enumerate(others):
        s.finding(f"c_{n}", "s_1", outcome=(HF,), outcome_label=f"heart failure {n}", **given)
    return run_synthesis(s.root, load_profile(), VOCAB)["estimates"]["c_quiet"]


INSULIN_ARM = dict(comparator=(204, "insulin glargine"), label={})          # another comparison of the study
DPP4_FIRST = dict(intervention=(DPP4, "DPP-4 inhibitor users"), comparator=(GLP1, "GLP-1 RA use"))


def test_an_unclear_direction_is_inferred_from_the_same_comparison_only(tmp_path):
    same = dict(value=1.6, ci=(1.2, 2.0), label={})                    # harm: the size of the effect is irrelevant
    found = _several(tmp_path / "a", same, INSULIN_ARM)
    assert found["direction_source"] == "from_other_findings"
    assert found["value"] == 0.9 and found["inverted"] is False
    alone = _several(tmp_path / "b", INSULIN_ARM)                         # clear, but another comparison
    assert alone["direction_source"] == "unknown" and alone["value"] is None


def test_the_reference_arm_counts_not_the_order_the_arms_are_listed_in(tmp_path):
    # Listed DPP-4 first and reported "reversed": the ratio is still relative to DPP-4.
    found = _several(tmp_path, dict(DPP4_FIRST, label={"orientation": "reversed"}), INSULIN_ARM)
    assert found["direction_source"] == "from_other_findings" and found["inverted"] is False
    found = _several(tmp_path / "c", dict(DPP4_FIRST, label={}), INSULIN_ARM)     # relative to GLP-1 RA
    assert found["direction_source"] == "from_other_findings" and found["inverted"] is True


def test_one_finding_the_other_way_round_leaves_it_unknown(tmp_path):
    found = _several(tmp_path, dict(label={}), dict(label={}), dict(label={"orientation": "reversed"}), INSULIN_ARM)
    assert found["direction_source"] == "unknown" and found["direction_reason"] == "several_comparisons"


def test_a_crude_ratio_is_unadjusted_whatever_the_models_said(tmp_path):
    s = _Store(tmp_path / "store")
    s.study("s_1")
    s.finding("c_crude", "s_1", effect="crude HR", value=1.05, ci=(0.75, 1.47), label={"author_primary": True})
    s.finding("c_model", "s_1", effect="Multivariable HR", value=0.9, ci=(0.7, 1.2),
              label={"adjustment": "partly_adjusted"})
    result = run_synthesis(s.root, load_profile(), VOCAB)
    pick = _pick(_question(result)["studies"][0])
    assert (pick["primary"], pick["secondary"], pick["decided_by"]) == ("c_model", ["c_crude"], "adjustment")
    assert result["estimates"]["c_crude"]["analysis"]["adjustment"] == "unadjusted"


def test_a_combined_outcome_leaves_the_cancer_question_to_the_cancer_only_result(tmp_path):
    store = _Store(tmp_path)
    store.study("s_1")
    # The combined outcome is the paper's headline; the cancer alone is a secondary result.
    store.finding("c_1", "s_1", value=0.7, outcome_label="thyroid cancer or heart failure",
                  stated="GLP-1 RA vs DPP-4 inhibitors")
    store.finding("c_2", "s_1", value=0.9, outcome_label="thyroid cancer",
                  stated="GLP-1 RA vs DPP-4 inhibitors")
    codes = read_codes(tmp_path, "c_1")
    codes.outcome.concept_ids = [THYROID, HF]
    write_codes(tmp_path, codes)
    result = run_synthesis(tmp_path, load_profile(), VOCAB)
    picks = {q["key"]["outcome"]: q["studies"][0]["picks"][0]["primary"] for q in result["questions"]}
    assert picks == {"thyroid": "c_2", "composite:thyroid": "c_1"}
    note = result["composites"]["composite:thyroid"]
    assert "differ" in note["definition"] and note["own_wording"]


def test_a_population_taken_from_the_study_is_marked_on_the_finding(tmp_path):
    store = _Store(tmp_path)
    store.study("s_1")
    store.finding("c_1", "s_1")
    codes = read_codes(tmp_path, "c_1")
    codes.population.concept_ids, codes.population.status = [], "uncoded"
    codes.population.coder_status = "unspecified"
    claim = read_node(tmp_path / "claims" / "c_1.json")
    claim.population = Facet(label="Adults", quote="Adults who initiated an antidiabetic drug")
    codes.population.label = "Adults"
    write_node(claim, tmp_path / "claims" / "c_1.json")
    write_codes(tmp_path, codes)
    result = run_synthesis(tmp_path, load_profile(), VOCAB)
    assert result["questions"][0]["key"]["population"] == "t2d"
    assert result["estimates"]["c_1"]["population_basis"] == "drugs"


def test_a_synthesis_records_the_grouping_rules_it_was_made_with(tmp_path):
    from living_evidence.tools.dashboard.build import _synthesis_staleness
    store = _Store(tmp_path)
    store.study("s_1")
    store.finding("c_1", "s_1")
    result = run_synthesis(tmp_path, load_profile(), VOCAB)
    assert _synthesis_staleness(tmp_path, result) is None
    del result["inputs"]["rules"]                        # made before the rules changed
    assert _synthesis_staleness(tmp_path, result) == ["rules"]
