"""Tests for w1_fifth_reader.py. Run: python -m pytest -q -p no:cacheprovider test_w1_fifth_reader.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gold_match_strict as gm  # noqa: E402
import w1_fifth_reader as w  # noqa: E402


def est(reader, no, cell, role="Primary", subgroup="", in_text="prose", outcome="Thyroid cancer"):
    (e,), _ = gm.parse_effects(cell)
    g = {"reader": reader, "claim_no": no, "part": "", "population": "Adults with T2D", "subgroup": subgroup,
         "intervention": "GLP-1RA", "comparator": "DPP-4i", "outcome": outcome, "role": role,
         "window": "", "source": "Results", "effect_text": cell, **e}
    gm.tag(g)
    g["in_text"] = in_text
    return g


def test_identical_reader_finds_everything():
    x = [est("X", "Claim 1", "HR 0.80 (95% CI 0.70-0.91)"), est("X", "Claim 2", "HR 1.10 (95% CI 0.90-1.30)")]
    y = [w.as_extractor(est("Y", "Claim 1", "HR 0.80 (95% CI 0.70-0.91)")),
         w.as_extractor(est("Y", "Claim 2", "HR 1.10 (95% CI 0.90-1.30)"))]
    assert w.recall_cells(x, y)["S1-D1"] == (2, 2)


def test_missing_and_wrong_interval_are_not_found():
    x = [est("X", "Claim 1", "HR 0.80 (95% CI 0.70-0.91)"), est("X", "Claim 2", "HR 1.10 (95% CI 0.90-1.30)")]
    y = [w.as_extractor(est("Y", "Claim 1", "HR 0.80 (95% CI 0.70-0.92)"))]
    assert w.recall_cells(x, y)["S1-D1"] == (0, 2)


def test_cells_follow_the_reference_readers_roles_and_text():
    x = [est("X", "Claim 1", "HR 0.80 (95% CI 0.70-0.91)"),
         est("X", "Claim 2", "HR 0.60 (95% CI 0.50-0.72)", role="Subgroup analysis", subgroup="Women"),
         est("X", "Claim 3", "HR 0.95 (95% CI 0.85-1.06)", in_text="absent")]
    y = [w.as_extractor(est("Y", "Claim 1", "HR 0.80 (95% CI 0.70-0.91)")),
         w.as_extractor(est("Y", "Claim 2", "HR 0.60 (95% CI 0.50-0.72)", role="Subgroup analysis", subgroup="Women"))]
    cells = w.recall_cells(x, y)
    assert cells["S1-D1"] == (2, 3)
    assert cells["S1-D2"] == (2, 2)
    assert cells["S2-D1"] == (1, 2)
    assert cells["S2-D2"] == (1, 1)
