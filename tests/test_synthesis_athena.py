"""The Athena vocabulary index: built from a download, read through the Vocabulary interface."""
import json

import pytest

from living_evidence.tools.synthesis.athena import (
    AthenaIndex, VocabularyMissing, build_index, open_index, release_info, vocabulary_paths,
)

CONCEPT = """concept_id\tconcept_name\tdomain_id\tvocabulary_id\tconcept_class_id\tstandard_concept\tconcept_code\tvalid_start_date\tvalid_end_date\tinvalid_reason
1\tMalignant neoplastic disease\tCondition\tSNOMED\tDisorder\tS\t363346000\t20020131\t20991231\t
2\tMalignant tumor of thyroid gland\tCondition\tSNOMED\tDisorder\tS\t363478007\t20020131\t20991231\t
3\tThyroid carcinoma (morphology)\tObservation\tSNOMED\tMorph Abnormality\tS\tM-1\t20020131\t20991231\t
4\tRetired thyroid concept\tCondition\tSNOMED\tDisorder\t\tOLD\t20020131\t20200101\tD
5\tGlucagon-like peptide-1 (GLP-1) analogues\tDrug\tATC\tATC 4th\tC\tA10BJ\t19700101\t20991231\t
6\tsemaglutide\tDrug\tRxNorm\tIngredient\tS\t1991302\t20180105\t20991231\t
7\tsemaglutide 1 MG/ML\tDrug\tRxNorm\tClinical Drug Comp\tS\tX1\t20250804\t20991231\t
8\tType 2 diabetes mellitus\tCondition\tSNOMED\tDisorder\tS\t44054006\t20020131\t20991231\t
9\tICD thing\tCondition\tICD10CM\t3-char\t\tC73\t20260105\t20991231\t
"""
SYNONYM = """concept_id\tconcept_synonym_name\tlanguage_concept_id
2\tMalignant neoplasm of thyroid gland\t4180186
2\tCancer of thyroid\t4180186
2\tSchilddruesenkrebs\t4182504
6\tOzempic ingredient\t4180186
"""
ANCESTOR = """ancestor_concept_id\tdescendant_concept_id\tmin_levels_of_separation\tmax_levels_of_separation
1\t1\t0\t0
1\t2\t1\t1
2\t2\t0\t0
5\t6\t2\t2
5\t7\t3\t3
6\t6\t0\t0
"""


@pytest.fixture
def athena(tmp_path):
    folder = tmp_path / "athena"
    folder.mkdir()
    (folder / "CONCEPT.csv").write_text(CONCEPT, encoding="utf-8")
    (folder / "CONCEPT_SYNONYM.csv").write_text(SYNONYM, encoding="utf-8")
    (folder / "CONCEPT_ANCESTOR.csv").write_text(ANCESTOR, encoding="utf-8")
    return folder


@pytest.fixture
def index(athena, tmp_path):
    build_index(athena, tmp_path / "index.sqlite")
    return AthenaIndex(tmp_path / "index.sqlite")


def test_only_what_coding_needs_is_kept(index):
    assert index.concept(2).name == "Malignant tumor of thyroid gland"
    assert index.concept(5).concept_class == "ATC 4th" and index.concept(6).vocabulary == "RxNorm"
    assert index.concept(4) is None       # retired
    assert index.concept(7) is None       # a drug product, not an ingredient
    assert index.concept(9) is None       # another vocabulary


def test_lookup_by_code_and_ancestors(index):
    assert index.by_code("SNOMED", "363478007").concept_id == 2
    assert index.by_code("ATC", "A10BJ").concept_id == 5
    assert index.by_code("SNOMED", "nope") is None
    assert index.ancestors(2) == {2: 0, 1: 1}
    assert index.ancestors(6) == {6: 0, 5: 2}          # an ingredient sits under its ATC class
    assert index.ancestors(8) == {8: 0}                # no rows: just itself


def test_candidates_match_names_and_english_synonyms(index):
    by_synonym = index.candidates("malignant neoplasm of thyroid gland", "outcome", "condition")
    assert by_synonym[0]["concept_id"] == 2 and by_synonym[0]["code"] == "363478007"
    by_words = index.candidates("thyroid cancer", "outcome", "condition")
    assert 2 in [c["concept_id"] for c in by_words]
    assert all(c["concept_id"] != 3 for c in by_words)             # no tissue types for outcomes
    assert index.candidates("Schilddruesenkrebs", "outcome", "condition") == []   # not English


def test_drug_candidates_include_the_class_for_a_class_wording(index):
    found = index.candidates("GLP-1 receptor agonist", "intervention", "drug_class")
    assert found[0]["code"] == "A10BJ"
    assert index.candidates("semaglutide", "intervention", "drug")[0]["concept_id"] == 6


def test_release_information_is_recorded(index, athena):
    meta = index.meta()
    # Dated by every valid concept of the vocabulary, kept in the index or not:
    # the point is to say how recent the download is.
    assert meta["latest_valid_start"]["RxNorm"] == "20250804"
    assert meta["latest_valid_start"]["SNOMED"] == "20020131"
    assert "ICD10CM" not in meta["latest_valid_start"]
    assert meta["version"] is None and meta["concepts"] == 6
    (athena / "VOCABULARY.csv").write_text(
        "vocabulary_id\tvocabulary_name\tvocabulary_reference\tvocabulary_version\tvocabulary_concept_id\n"
        "None\tOMOP Standardized Vocabularies\tOMOP generated\tv5.0 27-FEB-26\t44819096\n",
        encoding="utf-8")
    assert release_info(athena)["version"] == "v5.0 27-FEB-26"


def test_a_folder_without_the_files_is_refused_with_their_names(tmp_path):
    with pytest.raises(VocabularyMissing, match="CONCEPT.csv"):
        build_index(tmp_path / "empty", tmp_path / "index.sqlite")


def test_paths_come_from_config_and_are_relative_to_it(tmp_path):
    cfg_path = tmp_path / "project" / "config.json"
    athena_dir, index_path = vocabulary_paths({}, cfg_path)
    assert athena_dir == tmp_path / "project" / "athena"
    assert index_path == tmp_path / "project" / ".cache" / "athena-index.sqlite"
    athena_dir, index_path = vocabulary_paths(
        {"standard_vocab": {"athena_dir": "/data/athena", "index_path": "idx/a.sqlite"}}, cfg_path)
    assert str(athena_dir) == "/data/athena"
    assert index_path == tmp_path / "project" / "idx" / "a.sqlite"


def test_opening_an_index_that_was_never_built_says_how_to_build_it(tmp_path):
    with pytest.raises(VocabularyMissing, match="vocab-index build"):
        open_index({}, tmp_path / "config.json")


def test_command_line_build_and_info(athena, tmp_path, capsys):
    from living_evidence.tools.schema.cli import main
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"standard_vocab": {"athena_dir": str(athena),
                                                  "index_path": "idx.sqlite"}}), encoding="utf-8")
    assert main(["vocab-index", "build", "--config", str(cfg)]) == 0
    built = json.loads(capsys.readouterr().out)
    assert built["concepts"] == 6 and (tmp_path / "idx.sqlite").exists()
    assert main(["vocab-index", "info", "--config", str(cfg)]) == 0
    assert json.loads(capsys.readouterr().out)["latest_valid_start"]["ATC"] == "19700101"


def test_command_line_synthesize_runs_and_records_the_phase(athena, tmp_path, capsys):
    from living_evidence.tools.schema.cli import main
    from living_evidence.tools.schema.mdio import write_node
    from living_evidence.tools.schema.models import Claim, Facet, Finding, Study
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"standard_vocab": {"athena_dir": str(athena),
                                                  "index_path": "idx.sqlite"}}), encoding="utf-8")
    store = tmp_path / "store"
    assert main(["init", str(store), "--query", "q"]) == 0
    for name in ("studies", "claims"):
        (store / name).mkdir(exist_ok=True)
    write_node(Study(study_id="s_1", venue_type="peer-reviewed-journal", title="T"),
               store / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO", population=Facet(label="p"),
                     intervention=Facet(label="i"), outcome=Facet(label="o"),
                     finding=Finding(effect="HR", value=1.0)), store / "claims" / "c_1.json")
    from living_evidence.tools.synthesis.codes import CodedFacet, StandardCodes, write_codes
    write_codes(store, StandardCodes(claim_id="c_1", study_id="s_1", population=CodedFacet(label="p"),
                                     intervention=CodedFacet(label="i"), outcome=CodedFacet(label="o")))
    capsys.readouterr()

    # Without an index the command says how to build one.
    assert main(["synthesize", "--store", str(store), "--config", str(cfg)]) == 1
    assert "vocab-index build" in json.loads(capsys.readouterr().out)["error"]

    assert main(["vocab-index", "build", "--config", str(cfg)]) == 0
    capsys.readouterr()
    assert main(["synthesize", "--store", str(store), "--config", str(cfg)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["counts"]["findings"] == 1 and out["counts"]["binned"]["not_coded"] == 1
    # The tiny test vocabulary lacks most of the profile's concepts, and the command says so.
    assert any("Obesity" in item for item in out["profile_concepts_missing_from_vocabulary"])
    state = json.loads((store / "state.json").read_text(encoding="utf-8"))
    assert state["phases"]["aggregate"]["status"] == "done"
    assert state["phases"]["aggregate"]["counts"]["questions"] == 0
    assert (store / "synthesis" / "synthesis.json").exists()


def test_command_line_code_dry_run_and_refusals(athena, tmp_path, capsys, monkeypatch):
    from living_evidence.agent import openrouter_judge
    from living_evidence.tools.schema.cli import main
    from living_evidence.tools.schema.mdio import write_node
    from living_evidence.tools.schema.models import Claim, Facet, Finding, Study
    from living_evidence.tools.synthesis.codes import codes_dir

    def forbidden(*_args, **_kwargs):
        raise AssertionError("a dry run must not use the network")

    monkeypatch.setattr(openrouter_judge.urllib.request, "urlopen", forbidden)
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"standard_vocab": {"athena_dir": str(athena),
                                                  "index_path": "idx.sqlite"}}), encoding="utf-8")
    store = tmp_path / "store"
    assert main(["init", str(store), "--query", "q"]) == 0
    for name in ("studies", "claims"):
        (store / name).mkdir(exist_ok=True)
    write_node(Study(study_id="s_1", venue_type="peer-reviewed-journal", title="T"),
               store / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     population=Facet(label="Adults with type 2 diabetes"),
                     intervention=Facet(label="semaglutide"),
                     comparator=Facet(label="Non-users"),
                     outcome=Facet(label="Obesity-related cancers"),
                     finding=Finding(effect="HR", value=1.0)), store / "claims" / "c_1.json")
    capsys.readouterr()

    assert main(["code", "--store", str(store), "--config", str(cfg), "--dry-run"]) == 1
    assert "vocab-index build" in json.loads(capsys.readouterr().out)["error"]

    assert main(["vocab-index", "build", "--config", str(cfg)]) == 0
    capsys.readouterr()
    assert main(["code", "--store", str(store), "--config", str(cfg), "--dry-run"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["dry_run"] is True and plan["distinct_labels"] == 4
    assert plan["decided_by_rule"] == 1 and plan["to_code"] == 3      # the composite needs no model
    assert plan["planned_calls"] == {"split": 6, "pick": 6, "judge_estimated": 0}
    assert plan["models"]["judge_model"] == "openai/gpt-6.1-terra"
    assert "content up to" in plan["vocabulary_release"]
    assert not codes_dir(store).exists()

    assert main(["code", "--store", str(store), "--config", str(cfg)]) == 1
    assert "openrouter_api_key" in json.loads(capsys.readouterr().out)["error"]
