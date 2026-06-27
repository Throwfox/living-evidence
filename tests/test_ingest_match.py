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
