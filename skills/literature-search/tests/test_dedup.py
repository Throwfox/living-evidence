from lit_search import dedup


def test_pmid_priority_keeps_higher_priority_source():
    records = [
        {"paper_id": "PMID:1", "title": "A", "source": "web"},
        {"paper_id": "PMID:1", "title": "A", "source": "pubmed"},
    ]
    deduped, flagged = dedup.dedup(records)
    assert len(deduped) == 1
    assert deduped[0]["source"] == "pubmed"
    assert flagged == []


def test_doi_dedup_when_no_pmid_keeps_higher_priority_source():
    records = [
        {"title": "B", "source": "scopus", "doi": "10.1/xyz"},
        {"title": "B", "source": "embase", "doi": "https://doi.org/10.1/XYZ"},
    ]
    deduped, flagged = dedup.dedup(records)
    assert len(deduped) == 1
    assert deduped[0]["source"] == "embase"  # embase outranks scopus


def test_fuzzy_title_match_is_flagged_not_discarded():
    records = [
        {"title": "Target trial emulation of GLP-1 agonists", "source": "pubmed"},
        {"title": "Target trial emulation of GLP1 agonists!", "source": "web"},
    ]
    deduped, flagged = dedup.dedup(records)
    assert len(deduped) == 1
    assert len(flagged) == 1
    assert flagged[0]["source"] == "web"


def test_distinct_titles_are_both_kept():
    records = [
        {"title": "Study one", "source": "pubmed"},
        {"title": "Completely different study", "source": "web"},
    ]
    deduped, flagged = dedup.dedup(records)
    assert len(deduped) == 2
    assert flagged == []
