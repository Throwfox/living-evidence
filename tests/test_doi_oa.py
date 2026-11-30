import json
import urllib.error

import pytest

from living_evidence.tools.sources.doi_oa import (
    DoiOaAccessDenied, DoiOaTransientError, FetchedBytes, discover, download_pdf,
    pdf_urls_from_landing,
)


def test_discover_returns_licensed_exact_doi_pdf():
    payload = {"doi": "10.1234/ABC", "is_oa": True,
               "best_oa_location": {"url_for_pdf": "https://x.test/a.pdf",
                                    "license": "cc-by", "host_type": "publisher"}}
    result = discover("https://doi.org/10.1234/abc", "me@example.org",
                      fetch=lambda _: json.dumps(payload).encode())
    assert result["disposition"] == "doi_oa_candidate"
    assert result["pdf_url"] == "https://x.test/a.pdf"


def test_discover_returns_every_distinct_licensed_pdf_candidate():
    payload = {
        "doi": "10.1234/abc", "is_oa": True,
        "best_oa_location": {
            "url_for_pdf": "https://publisher.test/a.pdf", "license": "cc-by"},
        "oa_locations": [
            {"url_for_pdf": "https://publisher.test/a.pdf", "license": "cc-by"},
            {"url_for_pdf": "https://repository.test/a.pdf", "license": "cc-by-nc",
             "host_type": "repository"},
        ],
    }
    result = discover("10.1234/abc", "me@example.org",
                      fetch=lambda _: json.dumps(payload).encode())
    assert [item["pdf_url"] for item in result["candidates"]] == [
        "https://publisher.test/a.pdf", "https://repository.test/a.pdf"]


def test_discover_preserves_auditable_landing_candidates():
    payload = {
        "doi": "10.1234/abc", "is_oa": True,
        "oa_locations": [{
            "url_for_landing_page": "https://repository.test/article",
            "license": "cc-by", "host_type": "repository"}],
    }
    result = discover("10.1234/abc", "me@example.org",
                      fetch=lambda _: json.dumps(payload).encode())
    assert result["disposition"] == "oa_landing_only"
    assert result["landing_candidates"][0]["landing_url"] == (
        "https://repository.test/article")


def test_landing_page_discovers_meta_and_relative_pdf_links():
    raw = (b'<meta content="https://repository.test/full.pdf" '
           b'name="citation_pdf_url">'
           b'<a href="/files/accepted.pdf?download=1">Download</a>')
    assert pdf_urls_from_landing(raw, "https://repository.test/article") == [
        "https://repository.test/full.pdf",
        "https://repository.test/files/accepted.pdf?download=1",
    ]


def test_explicit_pdf_download_link_precedes_suffix_hints_without_requiring_extension():
    raw = (b'<meta name="citation_pdf_url" content="https://repository.test/old.pdf">'
           b'<link rel="item" type="application/pdf" '
           b'href="https://repository.test/bitstreams/abc/download">')
    assert pdf_urls_from_landing(raw, "https://repository.test/article") == [
        "https://repository.test/bitstreams/abc/download", "https://repository.test/old.pdf"]


def test_landing_links_use_final_response_url_and_html_base_with_plain_bytes_fallback():
    html = (b'<base href="/files/"><base href="https://ignored.test/">'
            b'<link rel="item" type="Application/PDF; charset=binary" href="abc/download">')
    start = "https://hdl.handle.net/10347/39848"
    redirected = FetchedBytes(html, final_url="https://repository.test/entities/publication/one")
    assert pdf_urls_from_landing(redirected, start) == ["https://repository.test/files/abc/download"]
    # Existing injected transports returning plain bytes retain the caller's URL.
    assert pdf_urls_from_landing(html, start) == ["https://hdl.handle.net/files/abc/download"]


def test_nonpublic_html_base_is_rejected_without_rewriting_relative_target():
    rejected = []
    raw = (b'<base href="http://localhost:4000/">'
           b'<link type="application/pdf" href="bitstreams/abc/download">'
           b'<link type="application/pdf" href="https://repository.test/accepted">')
    assert pdf_urls_from_landing(raw, "https://repository.test/article", rejected=rejected) == [
        "https://repository.test/accepted"]
    assert rejected[0]["url"] == "http://localhost:4000/bitstreams/abc/download"


def test_discover_keeps_closed_and_ambiguous_license_distinct():
    closed = discover("10.1234/a", "me@example.org",
                      fetch=lambda _: json.dumps({"doi": "10.1234/a",
                                                  "is_oa": False}).encode())
    ambiguous = discover("10.1234/a", "me@example.org",
                         fetch=lambda _: json.dumps({
                             "doi": "10.1234/a", "is_oa": True,
                             "best_oa_location": {"url_for_pdf": "https://x.test/a.pdf",
                                                  "license": None}}).encode())
    assert closed["disposition"] == "closed_access"
    assert ambiguous["disposition"] == "license_ambiguous"


def test_discover_rejects_response_for_another_doi():
    result = discover("10.1234/a", "me@example.org",
                      fetch=lambda _: json.dumps({"doi": "10.1234/b",
                                                  "is_oa": True}).encode())
    assert result["disposition"] == "identity_mismatch"


def test_malformed_metadata_is_retried_before_success():
    calls = {"count": 0}

    def fetch(_):
        calls["count"] += 1
        if calls["count"] < 3:
            return b"{bad-json"
        return json.dumps({"doi": "10.1234/a", "is_oa": False}).encode()

    result = discover("10.1234/a", "me@example.org", fetch=fetch,
                      sleep=lambda _: None)
    assert calls["count"] == 3
    assert result["disposition"] == "closed_access"


def test_non_object_metadata_is_retried_and_never_crashes_with_attribute_error():
    calls = {"count": 0}

    def fetch(_):
        calls["count"] += 1
        return b"[]"

    with pytest.raises(DoiOaTransientError, match="JSON object"):
        discover("10.1234/a", "me@example.org", fetch=fetch,
                 sleep=lambda _: None)
    assert calls["count"] == 3


def test_malformed_location_shape_is_retried_as_metadata_failure():
    calls = {"count": 0}

    def fetch(_):
        calls["count"] += 1
        return json.dumps({"doi": "10.1234/a", "is_oa": True,
                           "oa_locations": "not-a-list"}).encode()

    with pytest.raises(DoiOaTransientError, match="oa_locations"):
        discover("10.1234/a", "me@example.org", fetch=fetch,
                 sleep=lambda _: None)
    assert calls["count"] == 3


def test_non_boolean_is_oa_is_retried_instead_of_becoming_truthy():
    calls = {"count": 0}

    def fetch(_):
        calls["count"] += 1
        return json.dumps({"doi": "10.1234/a", "is_oa": "false"}).encode()

    with pytest.raises(DoiOaTransientError, match="is_oa"):
        discover("10.1234/a", "me@example.org", fetch=fetch,
                 sleep=lambda _: None)
    assert calls["count"] == 3


def test_unknown_cc_label_and_non_http_pdf_url_are_not_accepted():
    unknown_license = discover("10.1234/a", "me@example.org", fetch=lambda _: json.dumps({
        "doi": "10.1234/a", "is_oa": True,
        "best_oa_location": {"url_for_pdf": "https://x.test/a.pdf",
                             "license": "cc-made-up"},
    }).encode())
    unsafe_url = discover("10.1234/a", "me@example.org", fetch=lambda _: json.dumps({
        "doi": "10.1234/a", "is_oa": True,
        "best_oa_location": {"url_for_pdf": "file:///tmp/a.pdf",
                             "license": "cc-by"},
    }).encode())
    assert unknown_license["disposition"] == "license_ambiguous"
    assert unsafe_url["disposition"] == "invalid_source_url"


def test_unknown_doi_http_404_is_not_a_transient_outage():
    calls = {"count": 0}

    def missing(url):
        calls["count"] += 1
        raise urllib.error.HTTPError(url, 404, "not found", {}, None)

    result = discover("10.1234/missing", "me@example.org", fetch=missing)
    assert result["disposition"] == "not_found"
    assert calls["count"] == 1


def test_publisher_http_403_is_access_denied_without_retry():
    calls = {"count": 0}

    def forbidden(url):
        calls["count"] += 1
        raise urllib.error.HTTPError(url, 403, "forbidden", {}, None)

    with pytest.raises(DoiOaAccessDenied, match="403"):
        download_pdf("https://publisher.test/article.pdf", fetch=forbidden)
    assert calls["count"] == 1
