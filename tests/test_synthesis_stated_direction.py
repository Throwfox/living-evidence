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
