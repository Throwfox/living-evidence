import json

from living_evidence.tools.sources.openalex_oa import discover


def test_openalex_returns_all_explicitly_licensed_pdf_locations():
    payload = {
        "id": "https://openalex.org/W1",
        "doi": "https://doi.org/10.1234/example",
        "display_name": "Example study",
        "locations_count": 4,
        "locations": [
            {"id": "pmh:first", "is_oa": True, "license": "cc-by",
             "pdf_url": "https://repo.example/one.pdf",
             "landing_page_url": "https://repo.example/one", "version": "acceptedVersion",
             "source": {"type": "repository", "display_name": "Repository"}},
            {"id": "pmh:second", "is_oa": True, "license": "cc-by-nc",
             "pdf_url": "https://repo2.example/two.pdf", "version": "submittedVersion",
             "source": {"type": "repository", "display_name": "Other repository"}},
            {"id": "doi:publisher", "is_oa": True, "license": None,
             "pdf_url": "https://publisher.example/ambiguous.pdf"},
            {"id": "pmh:landing", "is_oa": True, "license": "cc-by",
             "pdf_url": None, "landing_page_url": "https://repo.example/landing"},
        ],
    }

    result = discover(
        "10.1234/example", "team@example.org",
        fetch=lambda _url: json.dumps(payload).encode(), sleep=lambda _seconds: None)

    assert result["disposition"] == "openalex_oa_candidate"
    assert [row["pdf_url"] for row in result["candidates"]] == [
        "https://repo.example/one.pdf", "https://repo2.example/two.pdf"]
    assert result["landing_candidates"][0]["landing_url"] == (
        "https://repo.example/landing")


def test_openalex_rejects_doi_mismatch_and_ambiguous_license():
    mismatch = discover(
        "10.1234/requested", "",
        fetch=lambda _url: json.dumps({
            "doi": "https://doi.org/10.1234/other", "locations": []}).encode(),
        sleep=lambda _seconds: None)
    assert mismatch["disposition"] == "identity_mismatch"

    ambiguous = discover(
        "10.1234/requested", "",
        fetch=lambda _url: json.dumps({
            "doi": "https://doi.org/10.1234/requested",
            "locations": [{"is_oa": True, "license": "other-oa",
                           "pdf_url": "https://example.org/article.pdf"}],
        }).encode(), sleep=lambda _seconds: None)
    assert ambiguous["disposition"] == "license_ambiguous"
