"""Tests for field_agreement.py (no model calls).  Run: python3 -m pytest -q test_field_agreement.py"""
import csv
import json

import pytest

import field_agreement as F


def row(**over):
    base = {"paper": "W2-02", "reader": "Grace (reviewed)", "claim_no": "3", "part": "", "status": "strict",
            "measure": "HR", "value_s": "0.61", "lo_s": "0.42", "hi_s": "0.89",
            "population": "Adult cirrhotic patients with T2DM", "subgroup": "Men",
            "intervention": "GLP1-RA + Metformin", "comparator": "Metformin", "outcome": "5 year mortality",
            "window": "5 years after initiation of therapy", "role": "Primary", "pipe_claim_id": "c_1",
            "pipe_population": "Men with type 2 diabetes and compensated cirrhosis",
            "pipe_analysis_population": "Propensity score matched cohort, men only",
            "pipe_intervention": "Metformin plus GLP-1 receptor agonist", "pipe_comparator": "Metformin monotherapy",
            "pipe_outcome": "All-cause mortality", "pipe_time_frame": "5 years"}
    base.update(over)
    return base


def rating(**over):
    out = {f: ("same", "") for f in F.FIELDS}
    out.update(over)
    return out


def test_the_prompt_shows_both_records_and_the_estimate():
    text = F.user_prompt(row())
    assert text.startswith("ESTIMATE: HR 0.61 (0.42 to 0.89)")
    assert "subgroup: Men" in text and "analysis_population: Propensity score matched cohort, men only" in text
    assert "analysis role (context only): Primary" in text


def test_an_empty_subgroup_cell_means_the_whole_cohort_and_is_rated():
    r = row(subgroup="")
    assert F.gold_value(r, "subgroup") == F.WHOLE_COHORT
    assert "subgroup" not in F.preset(r)
    assert f"subgroup: {F.WHOLE_COHORT}" in F.user_prompt(r)


@pytest.mark.parametrize("empty", ["", "NA", "n/a", "Not reported", " - "])
def test_other_empty_reader_cells_are_not_rated(empty):
    final = F.combine(row(window=empty), rating(time_window=("different", "x")), rating())
    assert final["time_window"]["final"] == "gold_blank"
    assert final["outcome"]["final"] == "same"


def test_a_models_answer_is_read_leniently_but_only_known_verdicts_count():
    got = F.read_rating({"population": {"verdict": "Same", "note": ""}, "outcome": "compatible",
                         "comparator": {"verdict": "pipeline blank"}, "subgroup": {"verdict": "wrong"},
                         "intervention": 3})
    assert got == {"population": ("same", ""), "outcome": ("compatible", ""), "comparator": ("pipeline_blank", "")}
    assert F.read_rating("not a dict") == {}


def test_agreement_a_third_model_and_missing_ratings():
    a = rating(outcome=("same", ""), subgroup=("different", "men vs all"))
    b = rating(outcome=("compatible", "gold more specific"), subgroup=("different", ""))
    assert F.open_fields(row(), a, b) == ["outcome"]
    undecided = F.combine(row(), a, b)
    assert undecided["outcome"]["final"] == "unrated" and undecided["subgroup"]["final"] == "different"
    assert undecided["subgroup"]["note"] == "men vs all"
    decided = F.combine(row(), a, b, {"outcome": ("compatible", "gold more specific")})
    assert (decided["outcome"]["final"], decided["outcome"]["how"]) == ("compatible", "third model")
    assert (decided["outcome"]["a"], decided["outcome"]["b"]) == ("same", "compatible")
    one = F.combine(row(), rating(), {})
    assert one["population"]["how"] == "one rater only" and one["population"]["final"] == "same"
    assert F.combine(row(), {}, {})["population"]["final"] == "unrated"


def test_the_adjudication_prompt_lists_only_the_open_fields():
    a, b = rating(outcome=("same", "")), rating(outcome=("different", "another event"))
    text = F.adjudication_prompt(row(), a, b, ["outcome"])
    assert "RATERS\n  outcome: rater 1 = same; rater 2 = different (another event)" in text
    assert "population: rater" not in text


def test_shares_leave_out_fields_the_reader_left_empty():
    results = [
        (row(), F.combine(row(), rating(), rating())),
        (row(window=""), F.combine(row(window=""), rating(), rating())),
        (row(paper="W2-03"), F.combine(row(paper="W2-03"),
                                       rating(comparator=("different", "non-users vs DPP-4")),
                                       rating(comparator=("different", "")))),
    ]
    s = F.summarise(results)
    pooled = s["pooled"]
    assert pooled["pairs"] == 3 and pooled["pairs_with_no_different_or_missing_field"] == 2
    assert (pooled["time_window"]["rated"], pooled["time_window"]["gold_blank"]) == (2, 1)
    assert pooled["comparator"]["different"] == 1 and pooled["comparator"]["same_or_compatible_share"] == 0.667
    assert pooled["population"]["raters_gave_the_same_verdict_share"] == 1.0
    assert set(s["by_paper"]) == {"W2-02", "W2-03"} and s["by_paper"]["W2-03"]["pairs"] == 1


def _strict_folder(tmp_path, scored_set="dev"):
    folder = tmp_path / "strict"
    folder.mkdir()
    (folder / "strict_summary.json").write_text(json.dumps({"set": scored_set, "papers": [
        {"paper": "W2-02", "reader": "Grace (reviewed)", "reference": True},
        {"paper": "W2-02", "reader": "Tien-Yu (reviewed)", "reference": False}]}))
    rows = [row(), row(reader="Tien-Yu (reviewed)"), row(status="missed", pipe_claim_id="")]
    with open(folder / "strict_gold_estimates.csv", "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    return folder


def test_only_matched_pairs_of_the_reference_reader_are_loaded(tmp_path):
    folder = _strict_folder(tmp_path)
    pairs, scored_set = F.load_pairs(folder)
    assert scored_set == "dev" and [p["reader"] for p in pairs] == ["Grace (reviewed)"]
    assert len(F.load_pairs(folder, "all")[0]) == 2


def test_the_dry_run_sends_nothing_and_the_test_set_is_refused(tmp_path, capsys):
    assert F.main(["--strict", str(_strict_folder(tmp_path)), "--out", str(tmp_path / "out")]) == 0
    assert "Nothing was sent" in capsys.readouterr().out
    assert not (tmp_path / "out" / "field_agreement_rows.csv").exists()
    locked = tmp_path / "locked"
    locked.mkdir()
    with pytest.raises(SystemExit, match="locked"):
        F.main(["--strict", str(_strict_folder(locked, "test")), "--out", str(tmp_path / "out2")])
