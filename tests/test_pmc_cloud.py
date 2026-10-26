import json

from living_evidence.tools.sources.pmc_cloud import discover


def test_pmc_cloud_returns_licensed_pdf_and_text_candidates():
    listing = (b'<?xml version="1.0"?><ListBucketResult>'
               b'<CommonPrefixes><Prefix>PMC12345.1/</Prefix></CommonPrefixes>'
               b'</ListBucketResult>')
    metadata = {
        "pmcid": "PMC12345", "pmid": "40000001", "doi": "10.1234/example",
        "title": "Example", "license_code": "CC_BY_NC",
        "is_manuscript": "no", "is_pmc_openaccess": "yes",
        "pdf_url": "https://bucket.example/PMC12345.1.pdf?md5=abc",
        "text_url": "https://bucket.example/PMC12345.1.txt?md5=def",
    }

    def fetch(url):
        return json.dumps(metadata).encode() if "/metadata/" in url else listing

    result = discover(
        "12345", pmid="40000001", doi="10.1234/example",
        fetch=fetch, sleep=lambda _seconds: None)
    assert result["disposition"] == "pmc_cloud_candidate"
    assert [row["file_type"] for row in result["candidates"]] == ["pdf", "text"]
    assert all(row["license"] == "CC_BY_NC" for row in result["candidates"])


def test_pmc_cloud_rejects_identity_conflict_and_ambiguous_license():
    listing = (b'<ListBucketResult><CommonPrefixes>'
               b'<Prefix>PMC12345.1/</Prefix></CommonPrefixes></ListBucketResult>')

    conflict = discover(
        "PMC12345", pmid="40000001",
        fetch=lambda url: (json.dumps({
            "pmcid": "PMC12345", "pmid": "49999999", "license_code": "CC_BY",
            "pdf_url": "https://bucket.example/a.pdf"}).encode()
                           if "/metadata/" in url else listing),
        sleep=lambda _seconds: None)
    assert conflict["disposition"] == "identity_mismatch"

    tdm = discover(
        "PMC12345",
        fetch=lambda url: (json.dumps({
            "pmcid": "PMC12345", "license_code": "TDM",
            "text_url": "https://bucket.example/a.txt"}).encode()
                           if "/metadata/" in url else listing),
        sleep=lambda _seconds: None)
    assert tdm["disposition"] == "tdm_only"
    assert tdm["candidates"][0]["use_restriction"] == "text_mining_only"
    assert tdm["redistribution_allowed"] is False
