"""Setting repeats aside: nothing is lost, it can be undone, and it runs after extraction."""
import json

import pytest

from living_evidence.tools.claims.repeats_store import (
    decide, plan_repeats, read_record, restore_repeats, review_rows, set_aside_by_hand,
    set_aside_claims, set_repeats_aside)
from living_evidence.tools.fidelity.run import check_is_current, claims_by_study, load_rows, run_fidelity
from living_evidence.tools.fidelity.results import completeness_results
from living_evidence.tools.pipeline.extract_run import run_extract
from living_evidence.tools.schema.cli import main
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Study, VenueType
from living_evidence.tools.state.step_status import study_steps_waiting
from tests.test_extract_one_study import DRAFT, Extractor
from tests.test_repeats import claim


@pytest.fixture
def store(tmp_path):
    root = tmp_path / "demo"
    for name in ("studies", "claims"):
        (root / name).mkdir(parents=True)
    rows = [claim("c_txt", time="15 years", analysis="Primary"), claim("c_abs"),
            claim("c_img", ci=(0.03, 0.74), section="## Figures and tables read from images"),
            claim("c_women", population="Women with T2D"), claim("c_other", outcome="Breast cancer")]
    for row in rows:
        write_node(row, root / "claims" / f"{row.claim_id}.json")
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal, title="T", body="B",
                     identifiers={"pmid": "1"}, claims=[r.claim_id for r in rows]),
               root / "studies" / "s_1.json")
    return root


def ids(store):
    return {p.stem for p in (store / "claims").glob("c_*.json")}


def everything(store):
    return {str(p.relative_to(store)): p.read_bytes() for p in sorted(store.rglob("*")) if p.is_file()}


def test_a_plan_counts_and_changes_nothing(store):
    before = everything(store)
    plan = plan_repeats(store)
    assert (plan["findings"], plan["repeats"], plan["conflicts"], plan["remaining"]) == (5, 1, 1, 3)
    assert plan["estimates_in_conflict"] == 1 and plan["possible"] >= 1
    assert everything(store) == before


def test_repeats_are_moved_with_their_sources_and_can_be_put_back(store):
    before = everything(store)
    result = set_repeats_aside(store, now="2026-12-26T00:00:00+00:00")
    assert result["set_aside"] == 2 and ids(store) == {"c_txt", "c_women", "c_other"}
    assert set(read_node(store / "studies" / "s_1.json").claims) == ids(store)
    entry = read_record(store)["kept"]["c_txt"]
    assert {(o["claim_id"], o["kind"], o["place"]) for o in entry} == {
        ("c_abs", "repeat", "text"), ("c_img", "conflict", "figure or table image")}
    assert next(o for o in entry if o["kind"] == "conflict")["result"] == "HR 0.52 (0.03 to 0.74)"
    assert set_repeats_aside(store)["set_aside"] == 0             # nothing left to do
    assert restore_repeats(store)["restored"] == 2
    after = everything(store)
    assert {k: v for k, v in after.items() if k.startswith("claims/")} == {
        k: v for k, v in before.items() if k.startswith("claims/")}
    assert set(read_node(store / "studies" / "s_1.json").claims) == ids(store)


def test_a_finding_put_back_by_hand_stays(store):
    set_repeats_aside(store)
    restore_repeats(store, ["c_img"])
    assert "c_img" in ids(store) and "c_abs" not in ids(store)
    assert set_repeats_aside(store)["set_aside"] == 0 and "c_img" in ids(store)
    with pytest.raises(ValueError):
        restore_repeats(store, ["c_nope"])


def test_a_group_can_grow_and_the_earlier_repeats_stay_recorded(store):
    set_repeats_aside(store)
    write_node(claim("c_late"), store / "claims" / "c_late.json")
    assert set_repeats_aside(store)["set_aside"] == 1
    assert {o["claim_id"] for o in read_record(store)["kept"]["c_txt"]} == {"c_abs", "c_img", "c_late"}


def test_a_finished_completeness_check_stays_valid(store):
    class Judge:
        def settle(self, title, abstract, numbers, claims):
            return [{"n": n["n"], "is": "result", "claim_ids": ["c_abs"]} for n in numbers]
    path = store / "studies" / "s_1.json"
    write_node(read_node(path).model_copy(update={"body": "Ovarian cancer was rarer (HR 0.31)."}), path)
    run_fidelity(store, Judge())
    set_repeats_aside(store)
    study = read_node(store / "studies" / "s_1.json")
    row = load_rows(store)[0]
    assert check_is_current(row, study, claims_by_study(store)["s_1"], set_aside_claims(store))
    assert "fidelity" not in {s["key"] for s in study_steps_waiting(store, "s_1")}
    shown = completeness_results(store)["studies"][0]
    assert not shown["changed"] and shown["different"][0]["findings"][0]["claim_id"] == "c_abs"
    write_node(claim("c_new", outcome="Lung cancer"), store / "claims" / "c_new.json")
    assert not check_is_current(row, study, claims_by_study(store)["s_1"], set_aside_claims(store))


def test_a_curated_project_is_left_alone(store):
    (store / "curated_claims").mkdir()
    write_node(claim("c_txt"), store / "curated_claims" / "c_txt.json")
    (store / "claim-curation.json").write_text(json.dumps(
        {"active": True, "active_claims_dir": "curated_claims", "counts": {"curated_claims": 1}}))
    with pytest.raises(ValueError, match="curated"):
        set_repeats_aside(store)


class Twice(Extractor):
    """Reads the same estimate twice, in other words."""
    def extract(self, text, scope, title, study_type=None):
        first = super().extract(text, scope, title, study_type)[0]
        second = json.loads(json.dumps(DRAFT))
        second["population"] = {"label": "patients", "quote": "adults"}
        second["intervention"] = {"label": "GLP-1 receptor agonist use", "quote": "GLP-1 RA"}
        return [first, second]


def test_extraction_sets_repeats_aside_and_a_new_reading_starts_clean(tmp_path):
    for name in ("studies", "claims", "fulltext"):
        (tmp_path / name).mkdir()
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal, title="s_1",
                     identifiers={"pmid": "1"}, study_type="primary"), tmp_path / "studies" / "s_1.json")
    (tmp_path / "fulltext" / "s_1.txt").write_text(
        "In adults GLP-1 RA against insulin gave cancer HR 0.8 (0.7-0.9).", encoding="utf-8")
    result = run_extract(tmp_path, Twice(), look_online=False)
    assert result["repeats_set_aside"] == 1 and result["store_integrity_errors"] == 0
    assert len(ids(tmp_path)) == 1 and len(list((tmp_path / "repeats").glob("c_*.json"))) == 1
    result = run_extract(tmp_path, Extractor(), look_online=False, study_ids=["s_1"])
    assert result["repeats_set_aside"] == 0 and not list((tmp_path / "repeats").glob("c_*.json"))
    assert read_record(tmp_path)["kept"] == {}


def test_the_command(store, capsys):
    before = everything(store)
    assert main(["repeats", "--store", str(store), "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["remaining"] == 3 and everything(store) == before
    assert main(["repeats", "--store", str(store)]) == 0
    assert json.loads(capsys.readouterr().out)["set_aside"] == 2
    assert main(["repeats", "--store", str(store), "--undo", "--finding", "c_img"]) == 0
    assert json.loads(capsys.readouterr().out)["restored"] == 1
    assert main(["repeats", "--store", str(store), "--undo"]) == 0
    assert len(ids(store)) == 5


def test_a_person_decides_about_pairs_and_matches(store):
    set_repeats_aside(store)
    rows = review_rows(store)
    assert [r["key"] for r in rows["conflicts"]] == ["c_img"]
    assert [r["key"] for r in rows["time_window"]] == ["c_abs"] and len(rows["all"]) == 2
    pair = rows["possible"][0]
    assert pair["claim_ids"] == ["c_txt", "c_women"] and pair["doubts"] == ["population"]
    decide(store, pair["key"], "different", note="women only")
    decide(store, "c_img", "extraction_error")
    set_repeats_aside(store)                                  # a new look keeps the decisions
    rows = review_rows(store)
    assert rows["possible"][0]["decided"]["note"] == "women only"
    assert rows["conflicts"][0]["decided"]["decision"] == "extraction_error"
    decide(store, pair["key"], "undo")
    assert review_rows(store)["possible"][0]["decided"] is None
    for key, decision in (("c_nope", "checked"), ("c_txt|c_other", "different"), ("c_img", "nonsense")):
        with pytest.raises(ValueError):
            decide(store, key, decision)


def test_a_pair_is_set_aside_by_hand_with_what_it_already_held(store):
    set_repeats_aside(store)
    set_aside_by_hand(store, "c_txt", "c_women")
    assert ids(store) == {"c_women", "c_other"} and review_rows(store)["possible"] == []
    assert {o["claim_id"] for o in read_record(store)["kept"]["c_women"]} == {"c_txt", "c_abs", "c_img"}
    for claim_id, keep in (("c_women", "c_women"), ("c_other", "c_txt"), ("../x", "c_other")):
        with pytest.raises(ValueError):
            set_aside_by_hand(store, claim_id, keep)
    restore_repeats(store, ["c_txt"])
    assert review_rows(store)["possible"][0]["decided"] is None


def test_the_command_records_decisions(store, capsys):
    def run(*args):
        code = main(["repeats", "--store", str(store), *args])
        return code, json.loads(capsys.readouterr().out)
    run()
    assert run("--finding", "c_img", "--mark", "extraction_error", "--note", "other row")[0] == 0
    assert run("--finding", "c_txt", "--finding", "c_women", "--mark", "different")[0] == 0
    listed = run("--list")[1]
    assert listed["conflicts"][0]["decided"]["note"] == "other row" and listed["possible"][0]["decided"]
    assert run("--finding", "c_women", "--same-as", "c_txt")[1] == {"set_aside": 1}
    assert run("--mark", "checked")[0] == 1


def test_two_values_for_one_result_keep_one_and_name_the_other(store, capsys):
    from living_evidence.tools.extract.results import two_values
    from living_evidence.tools.schema.models import SourceDisagreement
    table = claim("c_table", outcome="Melanoma", value=0.97, ci=(0.54, 1.73))
    table.finding.source_disagreement = SourceDisagreement(
        text_value="0.96 (0.53-1.75)", other_value="0.97 (0.54-1.73)", other_source="Table 3")
    for row in (claim("c_text", outcome="Melanoma", value=0.96, ci=(0.53, 1.75)), table):
        write_node(row, store / "claims" / f"{row.claim_id}.json")
    set_repeats_aside(store)
    run = ["repeats", "--store", str(store), "--mark", "conflict", "--finding"]
    assert main([*run, "c_table", "--same-as", "c_text", "--note", "abstract and results against Table 3"]) == 0
    capsys.readouterr()
    assert "c_table" not in ids(store) and "c_table" in {r["key"] for r in review_rows(store)["conflicts"]}
    found = two_values(store)
    assert found["c_text"] == [{"result": "HR 0.97 (0.54 to 1.73)", "place": "Table 3",
                                "note": "abstract and results against Table 3"}]
    assert found["c_txt"] == [{"result": "HR 0.52 (0.03 to 0.74)", "place": "figure or table image"}]
    decide(store, "c_img", "extraction_error")                      # the paper prints only one value
    assert "c_txt" not in two_values(store)
    # A finding with no second number noted has nothing to mark.
    assert main([*run, "c_other"]) == 1 and "error" in capsys.readouterr().out


def test_a_second_value_with_no_finding_of_its_own_can_be_written_down(store, capsys):
    from living_evidence.tools.extract.results import two_values
    run = ["repeats", "--store", str(store), "--mark", "conflict", "--finding", "c_other"]
    assert main([*run, "--other", "HR 0.91 (0.84-0.99)"]) == 1                  # where is it printed?
    assert main([*run, "--other", "HR 0.91 (0.84-0.99)", "--other-place", "results text", "--note", "Table 2 kept"]) == 0
    assert two_values(store)["c_other"] == [
        {"result": "HR 0.91 (0.84-0.99)", "place": "results text", "note": "Table 2 kept"}]
    path = store / "claims" / "c_other.json"
    row = read_node(path)
    row.finding.value = 0.5                                     # said about the number it had then
    write_node(row, path)
    assert "c_other" not in two_values(store)


def test_the_place_of_a_conflicting_finding_can_be_named(store):
    from living_evidence.tools.extract.results import two_values
    set_repeats_aside(store)
    set_aside_by_hand(store, "c_women", "c_other", conflict=True, place="abstract")
    assert two_values(store)["c_other"][0]["place"] == "abstract"
