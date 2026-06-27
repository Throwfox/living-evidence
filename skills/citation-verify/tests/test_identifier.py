from citation_verify.parsers.identifier import (
    extract_pmid, extract_doi, extract_nbk_id, extract_all, extract_isbn,
)


def test_pmid_bare():
    assert extract_pmid("38564681") == "38564681"
    assert extract_pmid("PMID:38564681") == "38564681"
    assert extract_pmid("PMID: 38564681") == "38564681"
    assert extract_pmid("pmid 38564681") == "38564681"
    assert extract_pmid("see https://pubmed.ncbi.nlm.nih.gov/38564681/") == "38564681"


def test_pmid_rejects_short_or_long():
    assert extract_pmid("12") is None
    assert extract_pmid("1234567890123") is None
    assert extract_pmid("no number here") is None


def test_doi_bare():
    assert extract_doi("10.1200/JCO.23.01030") == "10.1200/JCO.23.01030"
    assert extract_doi("DOI:10.1200/JCO.23.01030") == "10.1200/JCO.23.01030"
    assert extract_doi("https://doi.org/10.1200/JCO.23.01030") == "10.1200/JCO.23.01030"


def test_doi_strips_trailing_punctuation():
    assert extract_doi("10.1200/JCO.23.01030.") == "10.1200/JCO.23.01030"
    assert extract_doi("(10.1200/JCO.23.01030)") == "10.1200/JCO.23.01030"


def test_nbk_id():
    assert extract_nbk_id("NBK202108") == "NBK202108"
    assert extract_nbk_id("https://www.ncbi.nlm.nih.gov/books/NBK202108/") == "NBK202108"
    assert extract_nbk_id("nbk202108") == "NBK202108"


def test_extract_all_combines():
    hints = extract_all(
        "Unger 2024 JCO (PMID:38564681, DOI:10.1200/JCO.23.01030)"
    )
    assert hints["pmid"] == "38564681"
    assert hints["doi"] == "10.1200/JCO.23.01030"


def test_isbn_extraction():
    assert extract_isbn("ISBN 978-0-309-21336-2") == "9780309213362"
    assert extract_isbn("ISBN-13: 978-0-309-21336-2") == "9780309213362"
    assert extract_isbn("9780309213362") == "9780309213362"
    assert extract_isbn("0-309-21336-X") == "030921336X"   # ISBN-10 with check digit X
    assert extract_isbn("no isbn here") is None


def test_extract_all_includes_isbn():
    hints = extract_all("IOM 2010 (NBK:NBK202108, ISBN:978-0-309-21336-2)")
    assert hints["nbk_id"] == "NBK202108"
    assert hints["isbn"] == "9780309213362"
