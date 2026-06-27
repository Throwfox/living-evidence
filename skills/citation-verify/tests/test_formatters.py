from citation_verify.formatters import format_citation
from citation_verify.models import CanonicalRecord


def _unger():
    return CanonicalRecord(
        pmid="38564681", doi="10.1200/JCO.23.01030",
        title="Patterns of Trial Enrollment",
        authors=["Unger JM", "Vaidya R", "Hershman DL"],
        journal="J Clin Oncol", year=2024, volume="42", issue="13",
        pages="1488-1500", publication_type=["Journal Article"],
    )


def _book():
    return CanonicalRecord(
        pmid=None, doi="10.17226/12900",
        title="Transforming Clinical Research in the United States",
        authors=["Institute of Medicine"],
        container_title="National Academies Press",
        year=2010, publication_type=["Book"],
    )


def test_nlm_journal():
    s = format_citation(_unger(), style="nlm")
    assert "Unger JM" in s
    assert "J Clin Oncol" in s
    assert "2024;42(13):1488-1500" in s
    assert "doi:10.1200/JCO.23.01030" in s
    assert "PMID: 38564681" in s


def test_ama_journal():
    s = format_citation(_unger(), style="ama")
    assert "Unger JM" in s
    assert "J Clin Oncol" in s


def test_vancouver_journal():
    s = format_citation(_unger(), style="vancouver")
    assert "Unger JM" in s
    assert "2024" in s


def test_apa_journal():
    s = format_citation(_unger(), style="apa")
    assert "Unger" in s
    assert "(2024)" in s


def test_nlm_book():
    s = format_citation(_book(), style="nlm")
    assert "Institute of Medicine" in s
    assert "National Academies Press" in s
    assert "2010" in s
    assert "doi:10.17226/12900" in s


def test_unknown_style_raises():
    import pytest
    with pytest.raises(ValueError):
        format_citation(_unger(), style="harvard-bluebook")
