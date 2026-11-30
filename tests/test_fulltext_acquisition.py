"""Acquisition remains usable without an extractor or implicit network calls."""
import json
import urllib.error

import pytest

from living_evidence.tools.pipeline import extract_run
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Study, VenueType


def _study(store, *, pmid=None):
    (store / "studies").mkdir(exist_ok=True)
    identifiers = {"doi": "10.1234/recovery"}
    if pmid:
        identifiers["pmid"] = pmid
    study = Study(
        study_id="s_recovery01", venue_type=VenueType.peer_reviewed_journal,
        identifiers=identifiers, title="Repository recovery study", study_type="primary")
    write_node(study, store / "studies" / f"{study.study_id}.json")
    return study


def _pdf_text(_raw):
    return "Repository recovery study DOI: 10.1234/recovery\nResults HR 0.82."


def test_openalex_landing_recovers_without_unpaywall_email_and_reuses_source(
        tmp_path, monkeypatch):
    study = _study(tmp_path)
    original_study = (tmp_path / "studies" / f"{study.study_id}.json").read_bytes()
    monkeypatch.setattr(extract_run, "pdf_bytes_to_text", _pdf_text)
    requests = []

    def fetch(url):
        requests.append(url)
        if "api.openalex.org" in url:
            return json.dumps({
                "id": "https://openalex.org/W1", "doi": "10.1234/recovery",
                "display_name": study.title,
                "locations": [{
                    "is_oa": True, "license": "cc-by", "version": "acceptedVersion",
                    "landing_page_url": "https://repository.test/items/one",
                    "source": {"type": "repository"},
                }],
            }).encode()
        if url == "https://repository.test/items/one":
            return (b'<meta name="citation_pdf_url" content="/files/paper.pdf">'
                    b'<a href="/files/paper.pdf">Same PDF</a>')
        assert url == "https://repository.test/files/paper.pdf"
        return b"%PDF-1.4 fixture"

    def no_unpaywall(_url):
        pytest.fail("Unpaywall must not be requested without its contact configuration")

    first = extract_run.run_acquire_fulltext(
        tmp_path, oa_fetch=no_unpaywall, openalex_fetch=fetch, sleep=lambda _: None)
    assert first["studies_total"] == first["fulltext_verified"] == 1
    assert first["scope"] == "all" and first["selected_study_ids"] is None
    assert first["newly_acquired"] == first["pending_extraction"] == 1
    assert first["needs_fulltext"] == first["fulltext_errors"] == []
    assert first["fulltext_disposition_counts"] == {"openalex_oa_verified": 1}
    assert len(requests) == 3  # duplicate metadata/anchor resolves to one download
    entry = json.loads((tmp_path / "fulltext/index.json").read_text())[study.study_id]
    assert entry["extraction_pending"] is True
    assert entry["source_landing_url"] == "https://repository.test/items/one"
    assert entry["discovered_via"] == "licensed_landing_page"
    assert json.loads((tmp_path / "fulltext/acquisition.json").read_text()) == first
    assert not (tmp_path / "claims").exists()
    assert (tmp_path / "studies" / f"{study.study_id}.json").read_bytes() == original_study

    requests.clear()
    second = extract_run.run_acquire_fulltext(tmp_path, openalex_fetch=fetch)
    assert second["fulltext_verified"] == second["pending_extraction"] == 1
    assert second["newly_acquired"] == 0
    assert requests == []
    assert json.loads((tmp_path / "fulltext/acquisition.json").read_text()) == second
    assert not list((tmp_path / "fulltext").glob(".acquisition-*.tmp"))


def test_openalex_denied_pdf_continues_to_licensed_landing(tmp_path, monkeypatch):
    study = _study(tmp_path)
    monkeypatch.setattr(extract_run, "pdf_bytes_to_text", _pdf_text)
    requested = []

    def fetch(url):
        requested.append(url)
        if "api.openalex.org" in url:
            return json.dumps({
                "doi": "10.1234/recovery", "display_name": study.title,
                "locations": [
                    {"is_oa": True, "license": "cc-by",
                     "pdf_url": "https://publisher.test/blocked.pdf"},
                    {"is_oa": True, "license": "cc-by",
                     "landing_page_url": "https://repository.test/one"},
                ],
            }).encode()
        if url.endswith("/one"):
            return b'<link type="application/pdf" href="/paper.pdf">'
        if url.endswith("blocked.pdf"):
            raise urllib.error.HTTPError(url, 403, "denied", {}, None)
        assert url == "https://repository.test/paper.pdf"
        return b"%PDF-1.4 fixture"

    result = extract_run.run_acquire_fulltext(tmp_path, openalex_fetch=fetch)
    assert result["fulltext_verified"] == 1
    resolution = result["fulltext_resolutions"][0]
    assert "access_denied" in resolution["source_dispositions"]["openalex_oa"]
    assert "landing_pdf_discovered" in resolution["source_dispositions"]["openalex_oa_landing"]
    assert result["fulltext_recovery_disposition_counts"] == {}  # resolved, not actionable


def test_acquisition_preserves_tdm_route_alongside_invalid_pmc(tmp_path):
    study = _study(tmp_path, pmid="40000031")
    elink = (b'{"linksets":[{"linksetdbs":[{"dbto":"pmc",'
             b'"linkname":"pubmed_pmc","links":["12345"]}]}]}')
    empty_xml = (
        b'<article><front><article-meta>'
        b'<article-id pub-id-type="pmid">40000031</article-id>'
        b'<article-id pub-id-type="doi">10.1234/recovery</article-id>'
        b'<article-title>Repository recovery study</article-title>'
        b'</article-meta></front></article>')

    def cloud_fetch(url):
        if "list-type=2" in url:
            return (b'<ListBucketResult><CommonPrefixes><Prefix>PMC12345.1/</Prefix>'
                    b'</CommonPrefixes></ListBucketResult>')
        if "/metadata/" in url:
            return json.dumps({
                "pmcid": "PMC12345", "pmid": "40000031", "doi": "10.1234/recovery",
                "title": study.title, "license_code": "TDM",
                "text_url": "https://repository.test/restricted.txt",
            }).encode()
        pytest.fail("A TDM candidate must not be downloaded under the existing policy")

    result = extract_run.run_acquire_fulltext(
        tmp_path, fetch=lambda url: elink if "elink" in url else empty_xml,
        pmc_cloud_fetch=cloud_fetch, sleep=lambda _: None)
    assert result["fulltext_verified"] == 0
    assert result["fulltext_disposition_counts"] == {"invalid_fulltext": 1}
    assert result["fulltext_recovery_disposition_counts"]["tdm_only"] == 1
    assert result["fulltext_recovery_disposition_counts"]["invalid_fulltext"] == 1
    record = result["fulltext_resolutions"][0]
    assert record["source_dispositions"]["pmc_cloud"] == ["tdm_only"]
    assert "tdm_only" in result["needs_fulltext"][0]["observed_dispositions"]
    assert not (tmp_path / "fulltext/index.json").exists()

    # The normal extraction endpoint must expose the same recovery dimensions.
    from living_evidence.tools.extract.extractor import FakeExtractor
    extracted = extract_run.run_extract(
        tmp_path, FakeExtractor([]),
        fetch=lambda url: elink if "elink" in url else empty_xml,
        pmc_cloud_fetch=cloud_fetch, sleep=lambda _: None)
    assert extracted["fulltext_recovery_disposition_counts"]["tdm_only"] == 1
    assert extracted["fulltext_resolutions"][0]["source_dispositions"]["pmc_cloud"] == ["tdm_only"]


def test_acquisition_without_transports_does_not_enable_openalex_network(tmp_path, monkeypatch):
    _study(tmp_path)
    monkeypatch.setattr(extract_run.doi_oa, "_default_fetch",
                        lambda _url: pytest.fail("unexpected real transport"))
    result = extract_run.run_acquire_fulltext(tmp_path)
    assert result["studies_total"] == len(result["needs_fulltext"]) == 1
    assert result["newly_acquired"] == 0


def test_acquisition_rejects_unknown_selection_before_creating_run(tmp_path):
    _study(tmp_path)
    with pytest.raises(ValueError, match="unknown study IDs"):
        extract_run.run_acquire_fulltext(tmp_path, study_ids=["s_missing"])
    assert not (tmp_path / "_audit").exists()


def test_selected_acquisition_identifies_its_scope_in_the_saved_receipt(tmp_path):
    study = _study(tmp_path)
    other = study.model_copy(update={"study_id": "s_other0001"})
    write_node(other, tmp_path / "studies" / f"{other.study_id}.json")
    result = extract_run.run_acquire_fulltext(tmp_path, study_ids=[study.study_id])
    assert result["scope"] == "selected"
    assert result["selected_study_ids"] == [study.study_id]
    assert result["studies_total"] == 1 and result["studies_in_store"] == 2
    saved = json.loads((tmp_path / "fulltext/acquisition.json").read_text())
    assert saved["scope"] == "selected"
    assert [row["study_id"] for row in saved["fulltext_resolutions"]] == [study.study_id]


def test_selected_acquisition_preserves_other_study_status_and_extract_refreshes_it(tmp_path):
    from living_evidence.tools.extract.extractor import FakeExtractor

    study = _study(tmp_path)
    other = study.model_copy(update={"study_id": "s_other0001"})
    write_node(other, tmp_path / "studies" / f"{other.study_id}.json")
    first = extract_run.run_acquire_fulltext(tmp_path)
    old_map = json.loads((tmp_path / "fulltext/status.json").read_text())["studies"]
    assert set(old_map) == {study.study_id, other.study_id}
    assert not any(row["extraction_allowed"] for row in old_map.values())

    extract_run.run_acquire_fulltext(tmp_path, study_ids=[study.study_id])
    selected = json.loads((tmp_path / "fulltext/status.json").read_text())["studies"]
    assert selected[other.study_id] == old_map[other.study_id]
    assert selected[study.study_id]["checked_run_id"] != first["run_id"]
    saved_receipt = (tmp_path / "fulltext/acquisition.json").read_bytes()

    # A later source check from extraction supersedes the old negative receipt.
    (tmp_path / "fulltext" / f"{study.study_id}.txt").write_text(_pdf_text(b""))
    extracted = extract_run.run_extract(tmp_path, FakeExtractor([]))
    refreshed = json.loads((tmp_path / "fulltext/status.json").read_text())["studies"]
    assert refreshed[study.study_id]["extraction_allowed"] is True
    assert refreshed[study.study_id]["checked_run_id"] == extracted["run_id"]
    assert len(refreshed[study.study_id]["source_text_sha256"]) == 64
    assert refreshed[other.study_id]["extraction_allowed"] is False
    # Immutable per-run results and the acquisition receipt retain their own counts.
    assert (tmp_path / "fulltext/acquisition.json").read_bytes() == saved_receipt
    assert first["fulltext_verified"] == 0


def test_acquisition_receipt_replace_failure_preserves_previous_receipt(tmp_path, monkeypatch):
    _study(tmp_path)
    first = extract_run.run_acquire_fulltext(tmp_path)
    original_replace = type(tmp_path).replace

    def replace(path, target):
        if str(target).endswith("/acquisition.json"):
            raise OSError("simulated receipt replace failure")
        return original_replace(path, target)

    monkeypatch.setattr(type(tmp_path), "replace", replace)
    with pytest.raises(OSError, match="receipt replace failure"):
        extract_run.run_acquire_fulltext(tmp_path)
    assert json.loads((tmp_path / "fulltext/acquisition.json").read_text()) == first
    assert not list((tmp_path / "fulltext").glob(".acquisition-*.tmp"))


@pytest.mark.parametrize("backend", ["openalex", "unpaywall"])
@pytest.mark.parametrize("valid_alternative", [False, True])
def test_repository_localhost_download_is_invalid_not_transient(
        tmp_path, monkeypatch, backend, valid_alternative):
    # Reproduce the live PMID 39033874 repository metadata shape without any
    # network call: citation_pdf_url advertises its own localhost application.
    study = _study(tmp_path, pmid="39033874")
    monkeypatch.setattr(extract_run, "pdf_bytes_to_text", _pdf_text)
    unsafe = "http://localhost:4000/bitstreams/8f45f4aa/download"
    requests = []

    def fetch(url):
        requests.append(url)
        if "api.openalex.org" in url:
            return json.dumps({"doi": "10.1234/recovery", "display_name": study.title,
                               "locations": [{"is_oa": True, "license": "cc-by",
                                              "landing_page_url": "https://repository.test/item"}]}).encode()
        if "api.unpaywall.org" in url:
            return json.dumps({"doi": "10.1234/recovery", "title": study.title, "is_oa": True,
                               "oa_locations": [{"license": "cc-by",
                                                 "url_for_landing_page": "https://repository.test/item"}]}).encode()
        if url == "https://repository.test/item":
            html = f'<meta name="citation_pdf_url" content="{unsafe}">'
            if valid_alternative:
                html += '<a href="/accepted.pdf">Download accepted article</a>'
            return html.encode()
        assert url == "https://repository.test/accepted.pdf", "non-public URL reached fetch"
        return b"%PDF-1.4 fixture"

    kwargs = ({"openalex_fetch": fetch} if backend == "openalex" else {
        "oa_fetch": fetch, "unpaywall_email": "offline@example.org"})
    result = extract_run.run_acquire_fulltext(
        tmp_path, fetch=lambda _url: b'{"linksets":[]}', sleep=lambda _: None, **kwargs)
    record = result["fulltext_resolutions"][0]
    assert result["fulltext_errors"] == []
    assert not any("localhost" in url for url in requests)
    rejected = [row for row in record["attempts"] if row.get("disposition") == "invalid_source_url"]
    assert rejected and rejected[0]["pdf_url"] == unsafe
    assert result["fulltext_verified"] == int(valid_alternative)
    if not valid_alternative:
        assert record["disposition"] == "invalid_source_url"
        assert result["needs_fulltext"][0]["disposition"] == "invalid_source_url"
        assert result["fulltext_recovery_disposition_counts"]["invalid_source_url"] == 1


@pytest.mark.parametrize("location_field", ["pdf_url", "landing_page_url"])
def test_openalex_private_metadata_location_is_rejected_before_fetch(tmp_path, location_field):
    _study(tmp_path)
    calls = []

    def fetch(url):
        calls.append(url)
        assert "api.openalex.org" in url
        return json.dumps({"doi": "10.1234/recovery", "locations": [{
            "is_oa": True, "license": "cc-by",
            location_field: "http://192.168.1.1/paper.pdf"}]}).encode()

    result = extract_run.run_acquire_fulltext(tmp_path, openalex_fetch=fetch)
    assert len(calls) == 1
    assert result["needs_fulltext"][0]["disposition"] == "invalid_source_url"


@pytest.mark.parametrize("backend", ["openalex", "unpaywall"])
@pytest.mark.parametrize("relative", [False, True])
def test_handle_page_typed_pdf_download_recovers_despite_localhost_citation(
        tmp_path, monkeypatch, backend, relative):
    study = _study(tmp_path, pmid="39033874")
    monkeypatch.setattr(extract_run, "pdf_bytes_to_text", _pdf_text)
    handle = "https://hdl.handle.net/10347/39848"
    final = "https://minerva.usc.gal/entities/publication/943b02a7-473e-48e9-b0d2-bccfa0d84d49"
    path = "/bitstreams/c89c3bca-14bb-47e3-a9ca-46aebb86a883/download"
    pdf_url = "https://minerva.usc.gal" + path
    requests = []

    def fetch(url):
        requests.append(url)
        if "api.openalex.org" in url:
            return json.dumps({"doi": "10.1234/recovery", "display_name": study.title,
                               "locations": [{"is_oa": True, "license": "cc-by",
                                              "landing_page_url": handle}]}).encode()
        if "api.unpaywall.org" in url:
            return json.dumps({"doi": "10.1234/recovery", "title": study.title, "is_oa": True,
                               "oa_locations": [{"license": "cc-by",
                                                 "url_for_landing_page": handle}]}).encode()
        if url == handle:
            href = path.lstrip("/") if relative else pdf_url
            html = (f'<base href="/"><meta name="citation_pdf_url" '
                    f'content="http://localhost:4000{path}">'
                    f'<link href="{href}" rel="item" type="application/pdf">').encode()
            return extract_run.doi_oa.FetchedBytes(html, final_url=final)
        assert url == pdf_url, "invalid or incorrectly resolved candidate reached fetch"
        return b"%PDF-1.4 fixture"

    kwargs = ({"openalex_fetch": fetch} if backend == "openalex" else {
        "oa_fetch": fetch, "unpaywall_email": "offline@example.org"})
    result = extract_run.run_acquire_fulltext(
        tmp_path, fetch=lambda _url: b'{"linksets":[]}', sleep=lambda _: None, **kwargs)
    assert result["fulltext_verified"] == 1 and len(requests) == 3
    record = result["fulltext_resolutions"][0]
    assert "invalid_source_url" in record["observed_dispositions"]
    entry = json.loads((tmp_path / "fulltext/index.json").read_text())[study.study_id]
    assert entry["source_url"] == pdf_url
    assert entry["source_landing_url"] == handle
    assert entry["final_landing_url"] == final
