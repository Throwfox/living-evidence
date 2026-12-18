from living_evidence.tools.ingest.match import (
    extract_dois, extract_pmids, match_study, MatchResult)

_STUDIES = [
    ("s_aaa", {"pmid": "42233686", "doi": "10.1210/clinem/dgag223"},
     "GLP-1 Receptor Agonist Exposure and Malignancy Risk in Cushing's Syndrome"),
    ("s_bbb", {"pmid": "42252247", "doi": "10.1016/j.annonc.2026.04.013"},
     "GLP-1 receptor agonist use and cancer risk in obese nondiabetic adults"),
]


def test_extract_dois_normalizes_and_strips_trailing_punct():
    text = "see DOI: 10.1210/clinem/dgag223. Also 10.1016/J.ANNONC.2026.04.013)"
    out = extract_dois(text)
    assert "10.1210/clinem/dgag223" in out
    assert "10.1016/j.annonc.2026.04.013" in out      # lowercased, ')' stripped


def test_extract_pmids():
    assert extract_pmids("PMID: 42233686 and pmid 42252247") == ["42233686", "42252247"]
    assert extract_pmids("no identifiers here") == []


def test_match_by_doi():
    m = match_study("body text ... 10.1210/clinem/dgag223 ...", _STUDIES)
    assert (m.study_id, m.method) == ("s_aaa", "doi")
    assert m.score == 1.0


def test_match_by_pmid_when_no_doi():
    m = match_study("header\nPMID: 42252247\nabstract", _STUDIES)
    assert (m.study_id, m.method) == ("s_bbb", "pmid")


def test_match_by_fuzzy_title():
    page = ("GLP-1 Receptor Agonist Exposure and Malignancy Risk in Cushing's Syndrome\n"
            "Authors et al. Journal 2026. No machine-readable identifier on this page.")
    m = match_study(page, _STUDIES)
    assert m.study_id == "s_aaa" and m.method == "title" and m.score >= 0.85


def test_ambiguous_when_two_titles_both_match():
    studies = [
        ("s_x", {}, "GLP-1 and cancer outcomes in adults"),
        ("s_y", {}, "GLP-1 and cancer outcomes in adults"),   # identical title
    ]
    page = "GLP-1 and cancer outcomes in adults — a study"
    m = match_study(page, studies)
    assert m.study_id is None and m.method is None
    assert {c[0] for c in m.candidates} == {"s_x", "s_y"}


def test_unmatched_below_threshold():
    m = match_study("totally unrelated milk fat globule membrane content", _STUDIES)
    assert m.study_id is None and m.method is None and not m.candidates


def test_identifier_in_later_reference_page_cannot_match():
    text = "Wrong article header\fReferences include 10.1210/clinem/dgag223"
    result = match_study(text, _STUDIES)
    assert result.study_id is None


def test_duplicate_or_conflicting_exact_identifiers_are_ambiguous():
    duplicate = [
        ("s_1", {"doi": "10.1234/shared"}, "First"),
        ("s_2", {"doi": "10.1234/shared"}, "Second"),
    ]
    duplicated = match_study("DOI: 10.1234/shared", duplicate)
    conflicting = match_study(
        "10.1210/clinem/dgag223 and 10.1016/j.annonc.2026.04.013", _STUDIES)
    assert duplicated.study_id is None
    assert {sid for sid, _ in duplicated.candidates} == {"s_1", "s_2"}
    assert conflicting.study_id is None
    assert {sid for sid, _ in conflicting.candidates} == {"s_aaa", "s_bbb"}


def test_stored_doi_url_normalizes_for_exact_match():
    studies = [("s_1", {"doi": "https://doi.org/10.1234/ABC"}, "Title")]
    result = match_study("DOI: 10.1234/abc", studies)
    assert (result.study_id, result.method) == ("s_1", "doi")


def test_doi_and_pmid_pointing_to_different_studies_are_ambiguous():
    result = match_study(
        "DOI: 10.1210/clinem/dgag223 PMID: 42252247", _STUDIES)
    assert result.study_id is None
    assert {sid for sid, _ in result.candidates} == {"s_aaa", "s_bbb"}


def test_stored_decorated_pmid_is_normalized_for_exact_match():
    studies = [("s_1", {"pmid": "PMID: 42233686"}, "Title")]
    result = match_study("PMID: 42233686", studies)
    assert (result.study_id, result.method) == ("s_1", "pmid")


def test_a_doi_in_the_first_pages_footer_matches():
    """Two-column first pages run past 5,000 characters before the footer's DOI."""
    text = "Title\n" + "body text " * 540 + "\nDOI: 10.1210/clinem/dgag223\n\fpage two"
    assert len(text.split("\f")[0]) > 5000
    assert match_study(text, _STUDIES).method == "doi"


def test_a_short_first_page_does_not_hide_the_doi_on_the_next():
    text = "Title and authors\fAm J Example 2026;1:1-9. https://doi.org/10.1210/clinem/dgag223\nINTRODUCTION"
    assert match_study(text, _STUDIES).method == "doi"


def test_a_doi_on_the_third_page_or_after_8000_characters_cannot_match():
    third_page = "Page one\fPage two\fCited: 10.1210/clinem/dgag223"
    far = "x" * 8100 + " 10.1210/clinem/dgag223"
    assert match_study(third_page, _STUDIES).study_id is None
    assert match_study(far, _STUDIES).study_id is None


def test_a_reference_list_on_the_second_page_cannot_match():
    letter = "A short letter.\nSome text.\nReferences\n1. Someone. 10.1210/clinem/dgag223"
    assert match_study(letter, _STUDIES).study_id is None
