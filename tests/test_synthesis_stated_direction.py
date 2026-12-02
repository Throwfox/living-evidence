"""Reading a stated comparison ("A vs B") against a finding's two arms."""
import pytest

from living_evidence.tools.synthesis.direction import stated_orientation

GLP1 = "GLP-1 receptor agonist use"
DPP4 = "DPP-4 inhibitor users"
NON_USE = "Non-GLP-1 RA users"


@pytest.mark.parametrize("stated,intervention,comparator,expected", [
    ("GLP-1RA vs DPP-4i", GLP1, DPP4, "as_listed"),
    ("GLP-1 RA versus DPP4 inhibitors", GLP1, DPP4, "as_listed"),
    ("GLP1_RA vs DPP4", GLP1, DPP4, "as_listed"),
    ("DPP-4i vs GLP-1RA", GLP1, DPP4, "reversed"),
    ("GLP-1 RA compared with DPP-4 inhibitors", GLP1, DPP4, "as_listed"),
    ("DPP-4 inhibitors relative to GLP-1 RA", GLP1, DPP4, "reversed"),
    # A non-use arm names the drug too; the "non" must decide which arm it is.
    ("GLP-1 RA vs Non-GLP-1 RA", GLP1, NON_USE, "as_listed"),
    ("non-users vs GLP-1RA users", GLP1, NON_USE, "reversed"),
    ("GLP-1RA vs control", GLP1, "Control group (non-users)", "as_listed"),
    ("semaglutide vs sleeve gastrectomy", "Semaglutide", "Sleeve gastrectomy", "as_listed"),
    ("sleeve gastrectomy vs liraglutide", "Liraglutide", "Sleeve gastrectomy", "reversed"),
])
def test_a_clear_statement_is_read(stated, intervention, comparator, expected):
    assert stated_orientation(stated, intervention, comparator) == expected


@pytest.mark.parametrize("stated,intervention,comparator", [
    (None, GLP1, DPP4),
    ("", GLP1, DPP4),
    ("per 1-year increase in duration", GLP1, DPP4),         # not a comparison of two groups
    ("exposed vs unexposed", GLP1, DPP4),                     # names neither arm
    ("GLP-1RA vs DPP-4i", GLP1, None),                        # no comparator to match
    ("GLP-1 RA vs GLP-1 RA plus SGLT2i", GLP1, "GLP-1 RA plus SGLT2 inhibitor"),  # both sides fit both arms
    ("dual_therapy vs sglt2i_monotherapy", GLP1, "SGLT2 inhibitor"),              # one side unmatched
    ("A vs B vs C", GLP1, DPP4),
])
def test_anything_else_is_left_unread(stated, intervention, comparator):
    assert stated_orientation(stated, intervention, comparator) is None


@pytest.mark.parametrize("stated,intervention,comparator,expected", [
    # Plurals and the usual abbreviations name the same arm.
    ("GLP-1RA vs insulin", "GLP-1 receptor agonists", "Insulins", "as_listed"),
    ("GLP-1RA vs SU", "GLP-1 receptor agonists", "Sulfonylureas", "as_listed"),
    ("GLP-1 RA vs thiazolidinediones", "GLP-1 receptor agonist users", "Thiazolidinedione users",
     "as_listed"),
    ("GLP-1RA vs TZD", "GLP-1 receptor agonists", "Thiazolidinediones", "as_listed"),
    ("SGLT2i vs GLP-1RA", "GLP-1 receptor agonists", "SGLT2 inhibitor users", "reversed"),
    ("GLP-1 RA vs biguanides", "GLP-1 receptor agonist users", "Biguanide users", "as_listed"),
    ("liraglutide current use vs sulfonylureas current use", "Current liraglutide use",
     "Current sulfonylurea use", "as_listed"),
    ("DPP-4I vs GLP-1RA", "Glucagon-like peptide-1 receptor agonists",
     "Dipeptidyl peptidase-4 inhibitors", "reversed"),
    ("GLP1-RA vs BMS", "First-generation GLP-1 receptor agonists", "Bariatric metabolic surgery",
     "as_listed"),
    # "comparator" names the comparator arm, whatever it is.
    ("DPP-4I vs comparator", "Dipeptidyl peptidase-4 inhibitors",
     "Other second- or third-line antidiabetic drugs", "as_listed"),
    # Words that mark a group as not taking the drug.
    ("GLP-1 RA vs neither", "GLP-1 receptor agonist use", "Neither GLP-1 RA nor SGLT2 inhibitor",
     "as_listed"),
    ("GLP-1RA_Q4 vs untreated", "GLP-1RA treatment duration, highest quartile",
     "Untreated patients (no antidiabetic treatment)", "as_listed"),
    # A side that only says "users" names the arm that takes a drug, when the other does not.
    ("ever-user vs. never-user", "Anti-obesity medication (AOM) use", "AOM never-users",
     "as_listed"),
    ("exposed vs unexposed", "GLP-1 receptor agonist use", "No GLP-1RA exposure", "as_listed"),
])
def test_plurals_abbreviations_and_usage_words_are_read(stated, intervention, comparator, expected):
    assert stated_orientation(stated, intervention, comparator) == expected


@pytest.mark.parametrize("stated,intervention,comparator", [
    ("GLP-1RA vs SU", "GLP-1 receptor agonists", "Insulins"),               # SU does not name insulin
    ("GLP-1RA plus progestins vs progestins only",
     "GLP-1 receptor agonist combined with progestin", "Progestin alone"),  # both arms take progestin
    ("GLP-1RA initiation vs no GLP-1RA initiation", "GLP-1 receptor agonist use",
     "Basal insulin use"),                                                  # contradicts the arms
    ("users vs users", GLP1, DPP4),
])
def test_wider_reading_still_leaves_unclear_statements_unread(stated, intervention, comparator):
    assert stated_orientation(stated, intervention, comparator) is None


@pytest.mark.parametrize("stated,intervention,comparator,expected", [
    # A remark in brackets after the comparison is not part of it.
    ("Bariatric surgery vs GLP-1 RA (HR < 1 favors bariatric surgery)", "Bariatric surgery",
     "GLP-1 receptor agonists (GLP-1 RA only)", "as_listed"),
    # Brackets in an arm label that restate the comparison do not describe the arm.
    ("GLP-1 RA ever users vs never users",
     "GLP-1 receptor agonist use (time-varying, ever-use vs never-use)",
     "Never used GLP-1 receptor agonists", "as_listed"),
    # Brackets that describe the arm still count.
    ("GLP-1RA vs control", GLP1, "Control group (non-users)", "as_listed"),
])
def test_bracketed_remarks_are_read_for_what_they_are(stated, intervention, comparator, expected):
    assert stated_orientation(stated, intervention, comparator) == expected
