import pytest
from citation_verify.parsers.string_parser import (
    parse_citation_string, CitationTooLong, MAX_INPUT_CHARS,
)


def test_input_too_long_raises():
    """Codex Q9 hotfix: pathologically long input rejected at parser boundary."""
    huge = "10.1234/" + "x" * (MAX_INPUT_CHARS + 1)
    with pytest.raises(CitationTooLong):
        parse_citation_string(huge)


def test_input_at_cap_accepted():
    """Boundary case: exactly MAX_INPUT_CHARS is OK."""
    edge = "PMID:" + "1" * (MAX_INPUT_CHARS - len("PMID:"))
    parse_citation_string(edge)  # should not raise


def test_parse_pmid_only():
    q = parse_citation_string("PMID:38564681")
    assert q.hints["pmid"] == "38564681"
    assert "author" not in q.hints


def test_parse_doi_only():
    q = parse_citation_string("10.1200/JCO.23.01030")
    assert q.hints["doi"] == "10.1200/JCO.23.01030"


def test_parse_author_year_journal():
    q = parse_citation_string("Unger 2024 JCO")
    assert q.hints["author"] == "Unger"
    assert q.hints["year"] == 2024
    assert q.hints["journal"] == "JCO"


def test_parse_author_year_no_journal():
    q = parse_citation_string("Hay 2014")
    assert q.hints["author"] == "Hay"
    assert q.hints["year"] == 2014
    assert "journal" not in q.hints


def test_parse_book_label():
    q = parse_citation_string("IOM 2010")
    assert q.hints["author"] == "IOM"
    assert q.hints["year"] == 2010


def test_parse_combined_label_with_identifier():
    q = parse_citation_string("Unger 2024 JCO (PMID:38564681)")
    assert q.hints["pmid"] == "38564681"
    assert q.hints["author"] == "Unger"
    assert q.hints["year"] == 2024


def test_parse_unparseable_returns_query_with_empty_hints():
    q = parse_citation_string("???")
    assert q.hints == {}
    assert q.raw == "???"
