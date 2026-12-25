"""Tests for gold_match_strict.py. Run: python -m pytest -q -p no:cacheprovider test_gold_match_strict.py"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gold_match_strict as m  # noqa: E402


def one(cell):
    ests, note = m.parse_effects(cell)
    assert len(ests) == 1, (cell, ests, note)
    e = ests[0]
    return e["family"], e["value_s"], e["lo_s"], e["hi_s"]


@pytest.mark.parametrize("cell, expected", [
    ("HR 1.78, 95% CI 1.11–2.86", ("HR", "1.78", "1.11", "2.86")),
    ("HR, 0.62; 95% CI, 0.46–0.83; P = 0.003", ("HR", "0.62", "0.46", "0.83")),
    ("HR 1.05 (95% CI 0.86 to 1.27); P=0.82", ("HR", "1.05", "0.86", "1.27")),
    ("HR 0.484 (95% CI 0.470, 0.498); P=0.408", ("HR", "0.484", "0.470", "0.498")),
    ("HR 0.55, 95%CI 0.30-0.97; P=0.046", ("HR", "0.55", "0.30", "0.97")),
    ("HR 0.74 (95% CI, 0.37–1.49; P = 0.400)", ("HR", "0.74", "0.37", "1.49")),
    ("HR: 0.364, 95% CI: 0.168, 0.789", ("HR", "0.364", "0.168", "0.789")),
    ("HR 0.78 (0.51–1.20); P=0.260", ("HR", "0.78", "0.51", "1.20")),
    ("HR 1.96 (95% CI 0.18-20); P=0.578", ("HR", "1.96", "0.18", "20")),
    ("OR: 1.31 (1.12-1.53), P = 0.001", ("OR", "1.31", "1.12", "1.53")),
    ("RR 0.482, 95% CI 0.368–0.631; NNT = 336", ("RR", "0.482", "0.368", "0.631")),
    ("RD -0.31 (-0.59, 0.06) percentage points", ("RD", "-0.31", "-0.59", "0.06")),
    ("RD −0.27 (−0.38, −0.13) percentage points", ("RD", "-0.27", "-0.38", "-0.13")),
    ("5-year RD −0.37 percentage points; 95% CI −0.59 to −0.08 (Results; Table 2)", ("RD", "-0.37", "-0.59", "-0.08")),
    ("FIB-4 low (<1.45): HR, 0.74; 95% CI, 0.52–1.05; P = 0.091", ("HR", "0.74", "0.52", "1.05")),
    ("HR 0.86, 95% CI 0.82-0.89, P <0.01 (log-rank); E-value 1.60", ("HR", "0.86", "0.82", "0.89")),
    ("HR 0.62, 95% CI 0.57–0.67, P = 0.001; P-interaction (GLP-1 RA type) <0.001", ("HR", "0.62", "0.57", "0.67")),
    ("aHR (95% CI): 0.62 (0.46-0.83)", ("HR", "0.62", "0.46", "0.83")),
    ("adjusted hazard ratio 0.90 (95% CI 0.67–1.21)", ("HR", "0.90", "0.67", "1.21")),
    ("HR 0.97, 95% CI 0.89–1.05 (Table 2)", ("HR", "0.97", "0.89", "1.05")),
])
def test_parse_one_estimate(cell, expected):
    assert one(cell) == expected


def test_parse_two_estimates_in_one_cell():
    ests, _ = m.parse_effects("Calibrated HR 0.83 (0.57–1.27); P=0.33; uncalibrated HR 0.86 (0.59–1.24); P=0.41 (Table 3)")
    assert [(e["value_s"], e["lo_s"], e["hi_s"]) for e in ests] == [("0.83", "0.57", "1.27"), ("0.86", "0.59", "1.24")]
    ests, _ = m.parse_effects("OR: 1.28 (1.07-1.53), P = 0.008 ; HR, 1.28; 95% CI, 1.07-1.53")
    assert [e["family"] for e in ests] == ["OR", "HR"]


@pytest.mark.parametrize("cell, note", [
    ("HR not estimable (N/A; Table 2)", "measure_without_number"),
    ("Most recent HbA1c: 7.54 ± 1.8% vs 7.78 ± 1.9%; ΔHbA1c: −0.41 vs −0.33; P < 0.0001", "no_effect_measure"),
    ("", "empty"),
])
def test_cells_without_an_estimate(cell, note):
    assert m.parse_effects(cell) == ([], note)


def test_measure_family():
    assert m.family("aHR") == "HR" and m.family("Hazard ratio (adjusted)") == "HR"
    assert m.family("incidence rate ratio") == "IRR" and m.family("relative risk") == "RR"
    assert m.family("incidence rate") is None and m.family("") is None


def gold(cell, outcome="thyroid cancer", **kw):
    e = m.parse_effects(cell)[0][0]
    return {**e, "outcome": outcome, "comparator": "", "intervention": "", "population": "", "subgroup": "",
            "window": "", **kw}


def pipe(effect, value, lo, hi, outcome="thyroid cancer"):
    return {"effect": effect, "family": m.family(effect), "value": value, "lo": lo, "hi": hi, "outcome": outcome,
            "tok": m.tokens(outcome)}


def test_relation_classes():
    g = gold("HR 0.90, 95% CI 0.67–1.21")
    assert m.relation(g, pipe("HR", 0.9, 0.67, 1.21))[0] == "strict"
    assert m.relation(g, pipe("hazard ratio", 0.90, 1.21, 0.67))[0] == "strict"      # bounds swapped
    assert m.relation(g, pipe("OR", 0.9, 0.67, 1.21))[0] == "numbers_only"
    assert m.relation(g, pipe("", 0.9, 0.67, 1.21))[0] == "numbers_only"
    assert m.relation(g, pipe("HR", 0.9, None, None))[0] == "no_ci"
    assert m.relation(g, pipe("HR", 0.9, 0.70, 1.21))[0] == "conflict"
    assert m.relation(g, pipe("HR", 0.91, 0.70, 1.25))[0] is None
    g3 = gold("HR 0.622, 95% CI 0.550–0.704")
    assert m.relation(g3, pipe("HR", 0.62, 0.55, 0.7))[0] == "rounded"
    assert m.relation(g3, pipe("HR", 0.63, 0.55, 0.7))[0] is None


def test_risk_difference_may_be_rescaled():
    g = gold("RD -0.31 (-0.59, 0.06) percentage points")
    assert m.relation(g, pipe("risk difference", -0.0031, -0.0059, 0.0006)) == ("strict", True)
    assert m.relation(gold("HR 0.5, 95% CI 0.4-0.6"), pipe("HR", 50.0, 40.0, 60.0))[0] is None


def test_one_to_one_counts_a_repeat_once():
    g = [gold("HR 0.90, 95% CI 0.67–1.21")]
    p = [pipe("HR", 0.9, 0.67, 1.21), pipe("HR", 0.9, 0.67, 1.21), pipe("HR", 0.9, None, None),
         pipe("incidence rate", 4.2, None, None), pipe("HR", 1.5, 1.1, 2.0), pipe("", None, None, None)]
    g_status, p_status, partner, _ = m.match_paper(g, p)
    assert g_status == {0: "strict"}
    assert sorted(p_status.values()) == ["non_comparative", "not_in_gold", "repeat_of_gold", "repeat_of_gold", "strict"]
    assert 5 not in p_status                                  # a claim with no number is not scored


def test_one_to_one_prefers_most_pairs_then_best_labels():
    # two gold estimates share their numbers; each pipeline claim should go to the one with its outcome
    g = [gold("HR 1.28, 95% CI 1.07-1.53", outcome="acute pancreatitis"),
         gold("HR 1.28, 95% CI 1.07-1.53", outcome="pancreatic cancer")]
    p = [pipe("HR", 1.28, 1.07, 1.53, outcome="pancreatic cancer incidence"),
         pipe("HR", 1.28, 1.07, 1.53, outcome="acute pancreatitis admission")]
    g_status, p_status, partner, _ = m.match_paper(g, p)
    assert partner == {0: 1, 1: 0} and set(g_status.values()) == {"strict"}
    # a greedy choice would pair A with x and leave B without a partner; the assignment keeps both
    edges = {("A", "x"): 0.9, ("A", "y"): 0.8, ("B", "x"): 0.7}
    assert sorted(m.one_to_one(edges)) == [("A", "y"), ("B", "x")]


def test_scores_under_denominator_rules():
    base = dict(is_sensitivity=False, is_subgroup=False, cancer_outcome=True)
    golds = [dict(status="strict", in_text="prose", **base),
             dict(status="missed", in_text="absent", **base),
             dict(status="strict", in_text="table", **{**base, "is_sensitivity": True}),
             dict(status="missed", in_text="prose", **base)]
    statuses = ["strict", "strict", "not_in_gold", None]
    s = m.score(golds, statuses, {})
    assert (s["all gold estimates"]["tp"], s["all gold estimates"]["gold"], s["all gold estimates"]["pipeline"]) == (2, 4, 3)
    r = s["numbers are in the extractor's text"]
    assert (r["tp"], r["gold"]) == (2, 3) and abs(r["recall"] - 2 / 3) < 1e-9
    r = s["… and not a sensitivity analysis"]
    assert (r["tp"], r["gold"], r["pipeline"]) == (1, 2, 2)   # the claim paired with the sensitivity estimate is excused


def test_struck_through_text_is_left_out(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    from openpyxl.cell.rich_text import CellRichText, TextBlock
    from openpyxl.cell.text import InlineFont
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "5"
    ws.append(["", "Claim 1", "Claim 2"])
    ws.append(["PMID", 41749007.0, 41749007.0])
    ws.append(["Outcome", "Liver cancer", "Pancreatic cancer"])
    ws.append(["Analysis role", "Primary", "Sensitivity analysis"])
    ws.append(["Effect results", None, "HR 0.23 (0.11–0.51)"])
    ws.append(["Source", "Table 2", "Supplementary Table 2"])
    ws["B5"] = CellRichText("HR 0.47 (0.27–0.82); ", TextBlock(InlineFont(strike=True), "P=0.040"), " P=0.008")
    path = tmp_path / "gold.xlsx"
    wb.save(path)
    items, skipped = m.load_gold(path, "5", "41749007", "tester")
    assert [i["effect_text"] for i in items] == ["HR 0.47 (0.27–0.82);  P=0.008", "HR 0.23 (0.11–0.51)"]
    assert (items[0]["value_s"], items[0]["lo_s"], items[0]["hi_s"]) == ("0.47", "0.27", "0.82") and not skipped
    assert m.tag(items[1])["is_sensitivity"] and items[1]["source_named"] == "supplement+table"
    assert m.tag(items[0])["cancer_outcome"] and not items[0]["is_subgroup"]
