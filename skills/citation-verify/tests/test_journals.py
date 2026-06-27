"""Tests for the NLM journal abbreviation table."""
from citation_verify.journals import canonical_form, journals_equivalent


def test_canonical_known_abbreviation():
    assert canonical_form("Nat Biotechnol") == "nat biotechnol"
    assert canonical_form("Nature biotechnology") == "nat biotechnol"


def test_canonical_jco_aliases():
    assert canonical_form("J Clin Oncol") == "j clin oncol"
    assert canonical_form("Journal of Clinical Oncology") == "j clin oncol"
    assert canonical_form("JCO") == "j clin oncol"


def test_canonical_unknown_lowercased():
    """Unknown journal still gets normalized to lowercase to avoid case-only mismatch."""
    assert canonical_form("Some Random Journal") == "some random journal"


def test_equivalent_full_and_abbrev():
    assert journals_equivalent("Nat Biotechnol", "Nature biotechnology")
    assert journals_equivalent("JCO", "J Clin Oncol")
    assert journals_equivalent("JNCI", "J Natl Cancer Inst")


def test_not_equivalent_different_journals():
    assert not journals_equivalent("Nature", "Science")
    assert not journals_equivalent("J Clin Oncol", "JAMA")


def test_periods_stripped():
    assert journals_equivalent("J. Clin. Oncol.", "JCO")


def test_full_table_loads():
    from citation_verify.journals import _load_nlm_journals

    journals = _load_nlm_journals()

    assert len(journals) > 10_000
    assert any(j["full"] == "AANA journal" for j in journals)


def test_obscure_journal_resolves():
    assert canonical_form("AANA journal") == "aana j"
    assert journals_equivalent("AANA journal", "AANA J")
