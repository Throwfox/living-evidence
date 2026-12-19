from pathlib import Path
import json
from living_evidence.tools.pipeline.extract_run import run_extract
from living_evidence.tools.extract.extractor import FakeExtractor, ExtractorUnreachable
from living_evidence.tools.schema.mdio import write_md, read_md, read_node
from living_evidence.tools.schema.models import Study, VenueType

DRAFT = {
    "claim_relevance": {"disposition": "protocol_specific", "reason": "matches protocol"},
    "population": {"label": "adults", "quote": "adults", "confidence": 0.9},
    "intervention": {"label": "semaglutide", "quote": "sema", "confidence": 0.9},
    "outcome": {"label": "CRC incidence", "quote": "CRC", "confidence": 0.9},
    "finding": {"effect": "HR", "value": 0.82, "ci": [0.71, 0.95], "quote": "HR 0.82"},
    "_review": [],
}


def _mkstudy(store: Path, sid, pmid, title):
    s = Study(study_id=sid, venue_type=VenueType.peer_reviewed_journal,
              identifiers={"pmid": pmid}, title=title, study_type="primary")
    write_md(s, store / "studies" / f"{sid}.json", body="the abstract")


def test_extract_with_local_fulltext(tmp_path):
    (tmp_path / "studies").mkdir()
    (tmp_path / "fulltext").mkdir()
    _mkstudy(tmp_path, "s_aaa1111111", "40000001", "GLP-1 and CRC")
    (tmp_path / "fulltext" / "s_aaa1111111.txt").write_text("Full text: HR 0.82 for CRC.")

    r = run_extract(tmp_path, FakeExtractor([DRAFT]), scope="glp1 cancer", fetch=None)
    assert r["studies_extracted"] == 1 and r["claims"] == 1
    assert r["needs_fulltext"] == []
    claims = list((tmp_path / "claims").glob("c_*.json"))
    assert len(claims) == 1
    c = read_md(claims[0])
    assert c.outcome.label == "CRC incidence" and c.finding.value == 0.82
    assert c.provenance.fetched == "full-text"
    # study linked
    s = read_md(tmp_path / "studies" / "s_aaa1111111.json")
    assert s.claims == [c.claim_id]


def test_no_fulltext_goes_to_needs_list_not_extracted(tmp_path):
    (tmp_path / "studies").mkdir()
    _mkstudy(tmp_path, "s_bbb2222222", "40000002", "No fulltext study")
    # fetch returns an empty elink (no PMC) for any url
    def fetch(url):
        return b'{"linksets":[{"linksetdbs":[]}]}'
    r = run_extract(tmp_path, FakeExtractor([DRAFT]), fetch=fetch)
    assert r["studies_extracted"] == 0 and r["claims"] == 0
    assert len(r["needs_fulltext"]) == 1
    assert r["needs_fulltext"][0]["pmid"] == "40000002"


def test_extractor_unreachable_is_failopen(tmp_path):
    (tmp_path / "studies").mkdir(); (tmp_path / "fulltext").mkdir()
    _mkstudy(tmp_path, "s_ccc3333333", "40000003", "x")
    (tmp_path / "fulltext" / "s_ccc3333333.txt").write_text("full text")

    class Down:
        def extract(self, *a, **kw): raise ExtractorUnreachable("down")
    r = run_extract(tmp_path, Down(), fetch=None)
    assert r["extractor_unreachable"] == 1 and r["studies_extracted"] == 0


def test_flagged_claim_counted(tmp_path):
    (tmp_path / "studies").mkdir(); (tmp_path / "fulltext").mkdir()
    _mkstudy(tmp_path, "s_ddd4444444", "40000004", "x")
    (tmp_path / "fulltext" / "s_ddd4444444.txt").write_text("full text")
    d = {**DRAFT, "_review": ["finding"]}
    r = run_extract(tmp_path, FakeExtractor([d]), fetch=None)
    assert r["claims"] == 1 and r["flagged_claims"] == 1


def test_transient_pmc_error_routes_to_pmc_errors_not_needs_fulltext(tmp_path):
    (tmp_path / "studies").mkdir()
    _mkstudy(tmp_path, "s_eee5555555", "40000005", "rate-limited study")
    def always_429(url):
        raise OSError("HTTP 429")
    r = run_extract(tmp_path, FakeExtractor([DRAFT]), fetch=always_429, sleep=lambda s: None)
    assert r["studies_extracted"] == 0
    assert r["needs_fulltext"] == []
    assert len(r["pmc_errors"]) == 1 and r["pmc_errors"][0]["pmid"] == "40000005"


def test_verified_fulltext_persistence_failure_is_retryable_not_batch_crash(
        tmp_path, monkeypatch):
    import living_evidence.tools.pipeline.extract_run as module

    (tmp_path / "studies").mkdir()
    _mkstudy(tmp_path, "s_per5555555", "40000033", "Persistence study")
    elink = b'{"linksets":[{"linksetdbs":[{"dbto":"pmc","linkname":"pubmed_pmc","links":["13300000"]}]}]}'
    jats = (b'<article><front><article-meta>'
            b'<article-id pub-id-type="pmid">40000033</article-id>'
            b'<article-title>Persistence study</article-title>'
            b'</article-meta></front><body><p>Results.</p></body></article>')

    def fail_persist(*args, **kwargs):
        raise OSError("disk unavailable")

    monkeypatch.setattr(module, "_promote_version", fail_persist)
    result = run_extract(
        tmp_path, FakeExtractor([DRAFT]),
        fetch=lambda url: elink if "elink" in url else jats,
        sleep=lambda _: None)

    assert result["studies_extracted"] == 0
    assert result["needs_fulltext"] == []
    assert result["fulltext_errors"][0]["disposition"] == "transient_error"
    assert "fulltext_persist_failed" in result["fulltext_resolutions"][0]["attempts"][-1]["error"]


def test_post_extraction_index_finalize_failure_is_reported_and_retryable(
        tmp_path, monkeypatch):
    import living_evidence.tools.pipeline.extract_run as module

    (tmp_path / "studies").mkdir()
    _mkstudy(tmp_path, "s_fin5555555", "40000034", "Finalize study")
    elink = b'{"linksets":[{"linksetdbs":[{"dbto":"pmc","linkname":"pubmed_pmc","links":["13400000"]}]}]}'
    jats = (b'<article><front><article-meta>'
            b'<article-id pub-id-type="pmid">40000034</article-id>'
            b'<article-title>Finalize study</article-title>'
            b'</article-meta></front><body><p>Results.</p></body></article>')

    def fail_finalize(*args, **kwargs):
        raise OSError("index unavailable")

    monkeypatch.setattr(module, "_mark_fulltext_extracted", fail_finalize)
    result = run_extract(
        tmp_path, FakeExtractor([DRAFT]),
        fetch=lambda url: elink if "elink" in url else jats,
        sleep=lambda _: None)

    assert result["studies_extracted"] == 1 and result["claims"] == 1
    assert result["fulltext_errors"][0]["disposition"] == "transient_error"
    assert "fulltext_finalize_failed" in result["fulltext_errors"][0]["error"]


def test_pmc_fulltext_persisted_as_raw_xml(tmp_path):
    (tmp_path / "studies").mkdir()
    _mkstudy(tmp_path, "s_fff6666666", "40000006", "PMC study")
    ELINK = b'{"linksets":[{"linksetdbs":[{"dbto":"pmc","linkname":"pubmed_pmc","links":["10600001"]}]}]}'
    JATS = b'<pmc-articleset><article><front><article-meta>'\
           b'<article-id pub-id-type="pmid">40000006</article-id>'\
           b'<article-id pub-id-type="pmc">PMC10600001</article-id>'\
           b'<article-title>PMC study</article-title>'\
           b'<abstract><p>Body sentence about HR 0.5.</p></abstract></article-meta></front>'\
           b'<body><sec><p>Results: HR 0.5.</p></sec></body></article></pmc-articleset>'
    def fetch(url):
        return ELINK if "elink" in url else JATS
    r = run_extract(tmp_path, FakeExtractor([DRAFT]), fetch=fetch, sleep=lambda s: None)
    assert r["studies_extracted"] == 1
    index = json.loads((tmp_path / "fulltext" / "index.json").read_text())
    saved = tmp_path / "fulltext" / index["s_fff6666666"]["active_path"]
    assert saved.exists() and b"<body>" in saved.read_bytes()
    assert not (tmp_path / "fulltext" / "s_fff6666666.xml").exists()


def test_pmcid_stamped_on_study(tmp_path):
    (tmp_path / "studies").mkdir()
    _mkstudy(tmp_path, "s_ggg7777777", "40000007", "PMC study")
    ELINK = b'{"linksets":[{"linksetdbs":[{"dbto":"pmc","linkname":"pubmed_pmc","links":["10700001"]}]}]}'
    JATS = (b'<pmc-articleset><article><front><article-meta>'
            b'<article-id pub-id-type="pmid">40000007</article-id>'
            b'<article-id pub-id-type="pmc">PMC10700001</article-id>'
            b'<article-title>PMC study</article-title><abstract><p>HR 0.5.</p></abstract>'
            b'</article-meta></front><body><sec><p>Results: HR 0.5.</p></sec></body>'
            b'</article></pmc-articleset>')
    def fetch(url):
        return ELINK if "elink" in url else JATS
    run_extract(tmp_path, FakeExtractor([DRAFT]), fetch=fetch, sleep=lambda s: None)
    s = read_node(tmp_path / "studies" / "s_ggg7777777.json")
    assert s.identifiers.get("pmcid") == "10700001"


def test_wrong_pmc_article_is_quarantined_and_never_extracted(tmp_path):
    (tmp_path / "studies").mkdir()
    _mkstudy(tmp_path, "s_bad8888888", "40000008", "Expected GLP-1 study")
    elink = b'{"linksets":[{"linksetdbs":[{"dbto":"pmc","linkname":"pubmed_pmc","links":["10800001"]}]}]}'
    wrong = (b'<article><front><article-meta>'
             b'<article-id pub-id-type="pmid">99999999</article-id>'
             b'<article-title>Unrelated surgical case report</article-title>'
             b'</article-meta></front><body><p>Wrong.</p></body></article>')
    r = run_extract(tmp_path, FakeExtractor([DRAFT]),
                    fetch=lambda url: elink if "elink" in url else wrong,
                    sleep=lambda _: None)
    assert r["studies_extracted"] == 0
    assert r["needs_fulltext"][0]["disposition"] == "identity_mismatch"
    assert not (tmp_path / "fulltext" / "index.json").exists()
    audit = r["fulltext_resolutions"][0]
    assert audit["extraction_allowed"] is False
    assert audit["attempts"][-1]["conflicts"] == ["pmid", "title"]
    candidate = Path(audit["attempts"][-1]["candidate_path"])
    assert candidate.exists() and candidate.read_bytes() == wrong


def _pdf_with_text(text: str) -> bytes:
    import fitz
    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 72), text)
    raw = document.tobytes()
    document.close()
    return raw


def test_doi_oa_fallback_requires_license_and_exact_embedded_doi(tmp_path):
    (tmp_path / "studies").mkdir()
    study = Study(study_id="s_oa11111111", venue_type=VenueType.peer_reviewed_journal,
                  identifiers={"pmid": "40000009", "doi": "10.1234/example.9"},
                  title="Publisher OA study", study_type="primary")
    write_md(study, tmp_path / "studies" / "s_oa11111111.json", body="abstract")
    pdf = _pdf_with_text("Publisher OA study DOI: 10.1234/example.9 Results HR 0.82")

    def pmc_fetch(url):
        return b'{"linksets":[{"linksetdbs":[]}]}'

    def oa_fetch(url):
        if "api.unpaywall.org" in url:
            return json.dumps({
                "doi": "10.1234/example.9", "is_oa": True,
                "title": "Publisher OA study",
                "best_oa_location": {"url_for_pdf": "https://publisher.test/a.pdf",
                                     "url_for_landing_page": "https://publisher.test/a",
                                     "license": "cc-by", "host_type": "publisher",
                                     "version": "publishedVersion"},
            }).encode()
        return pdf

    r = run_extract(tmp_path, FakeExtractor([DRAFT]), fetch=pmc_fetch,
                    oa_fetch=oa_fetch, unpaywall_email="researcher@example.org",
                    sleep=lambda _: None)
    assert r["studies_extracted"] == 1
    assert r["fulltext_disposition_counts"] == {"doi_oa_verified": 1}
    index = json.loads((tmp_path / "fulltext" / "index.json").read_text())
    entry = index["s_oa11111111"]
    assert entry["source"] == "doi_oa" and entry["license"] == "cc-by"
    assert (tmp_path / "fulltext" / entry["active_path"]).read_bytes() == pdf


def test_doi_oa_ambiguous_license_stays_unresolved(tmp_path):
    (tmp_path / "studies").mkdir()
    study = Study(study_id="s_oa22222222", venue_type=VenueType.peer_reviewed_journal,
                  identifiers={"doi": "10.1234/example.10"}, title="OA study",
                  study_type="primary")
    write_md(study, tmp_path / "studies" / "s_oa22222222.json", body="abstract")

    def oa_fetch(url):
        assert "api.unpaywall.org" in url  # no PDF request is permitted
        return json.dumps({
            "doi": "10.1234/example.10", "is_oa": True,
            "best_oa_location": {"url_for_pdf": "https://publisher.test/a.pdf",
                                 "license": "publisher-specific-oa"},
        }).encode()

    r = run_extract(tmp_path, FakeExtractor([DRAFT]), fetch=None,
                    oa_fetch=oa_fetch, unpaywall_email="researcher@example.org")
    assert r["studies_extracted"] == 0
    assert r["needs_fulltext"][0]["disposition"] == "license_ambiguous"
    assert not (tmp_path / "fulltext" / "index.json").exists()


def test_doi_oa_publisher_403_is_explicitly_unresolved_not_transient(tmp_path):
    import urllib.error

    (tmp_path / "studies").mkdir()
    study = Study(study_id="s_oa40300000", venue_type=VenueType.peer_reviewed_journal,
                  identifiers={"doi": "10.1234/forbidden"}, title="OA study",
                  study_type="primary")
    write_md(study, tmp_path / "studies" / "s_oa40300000.json", body="abstract")

    def oa_fetch(url):
        if "api.unpaywall.org" in url:
            return json.dumps({
                "doi": "10.1234/forbidden", "is_oa": True,
                "best_oa_location": {"url_for_pdf": "https://publisher.test/a.pdf",
                                     "license": "cc-by"},
            }).encode()
        raise urllib.error.HTTPError(url, 403, "forbidden", {}, None)

    result = run_extract(tmp_path, FakeExtractor([DRAFT]), fetch=None,
                         oa_fetch=oa_fetch, unpaywall_email="researcher@example.org")
    assert result["fulltext_errors"] == []
    assert result["needs_fulltext"][0]["disposition"] == "access_denied"


def test_doi_oa_tries_next_licensed_location_after_first_is_denied(tmp_path):
    import urllib.error

    (tmp_path / "studies").mkdir()
    study = Study(study_id="s_oa403next0", venue_type=VenueType.peer_reviewed_journal,
                  identifiers={"doi": "10.1234/alternate"},
                  title="Alternate OA study", study_type="primary")
    write_md(study, tmp_path / "studies" / "s_oa403next0.json", body="abstract")
    pdf = _pdf_with_text(
        "Alternate OA study DOI: 10.1234/alternate Results HR 0.82")
    requested = []

    def oa_fetch(url):
        requested.append(url)
        if "api.unpaywall.org" in url:
            return json.dumps({
                "doi": "10.1234/alternate", "is_oa": True,
                "title": "Alternate OA study",
                "best_oa_location": {
                    "url_for_pdf": "https://publisher.test/blocked.pdf",
                    "license": "cc-by"},
                "oa_locations": [{
                    "url_for_pdf": "https://repository.test/available.pdf",
                    "license": "cc-by", "host_type": "repository"}],
            }).encode()
        if "blocked.pdf" in url:
            raise urllib.error.HTTPError(url, 403, "forbidden", {}, None)
        return pdf

    result = run_extract(tmp_path, FakeExtractor([DRAFT]), fetch=None,
                         oa_fetch=oa_fetch, unpaywall_email="researcher@example.org")
    assert result["studies_extracted"] == 1
    assert result["needs_fulltext"] == []
    assert requested[-2:] == [
        "https://publisher.test/blocked.pdf",
        "https://repository.test/available.pdf",
    ]
    resolution = result["fulltext_resolutions"][0]
    denied = [attempt for attempt in resolution["attempts"]
              if attempt.get("disposition") == "access_denied"]
    assert denied[0]["candidate_number"] == 1
    assert resolution["disposition"] == "doi_oa_verified"


def test_doi_oa_recovers_pdf_advertised_by_licensed_repository_landing(tmp_path):
    (tmp_path / "studies").mkdir()
    study = Study(
        study_id="s_landingpdf1", venue_type=VenueType.peer_reviewed_journal,
        identifiers={"doi": "10.1234/landing-pdf"},
        title="Repository landing study", study_type="primary")
    write_md(study, tmp_path / "studies" / "s_landingpdf1.json", body="abstract")
    pdf = _pdf_with_text(
        "Repository landing study DOI: 10.1234/landing-pdf Results HR 0.82")

    def fetch(url):
        if "api.unpaywall.org" in url:
            return json.dumps({
                "doi": "10.1234/landing-pdf", "is_oa": True,
                "title": "Repository landing study",
                "oa_locations": [{
                    "url_for_landing_page": "https://repository.test/item/1",
                    "license": "cc-by-nc", "host_type": "repository",
                }],
            }).encode()
        if url == "https://repository.test/item/1":
            return (b'<html><head><meta name="citation_pdf_url" '
                    b'content="https://repository.test/files/article.pdf">'
                    b'</head></html>')
        assert url == "https://repository.test/files/article.pdf"
        return pdf

    result = run_extract(
        tmp_path, FakeExtractor([DRAFT]), fetch=None, oa_fetch=fetch,
        unpaywall_email="researcher@example.org", sleep=lambda _: None)
    assert result["studies_extracted"] == 1
    resolution = result["fulltext_resolutions"][0]
    assert resolution["disposition"] == "doi_oa_verified"
    index = json.loads((tmp_path / "fulltext" / "index.json").read_text())
    entry = index["s_landingpdf1"]
    assert entry["source_landing_url"] == "https://repository.test/item/1"
    assert entry["discovered_via"] == "licensed_landing_page"


def test_openalex_recovers_explicitly_licensed_repository_copy(tmp_path):
    (tmp_path / "studies").mkdir()
    study = Study(
        study_id="s_openalex01", venue_type=VenueType.peer_reviewed_journal,
        identifiers={"doi": "10.1234/openalex"},
        title="OpenAlex repository study", study_type="primary")
    write_md(study, tmp_path / "studies" / "s_openalex01.json", body="abstract")
    pdf = _pdf_with_text(
        "OpenAlex repository study DOI: 10.1234/openalex Results HR 0.82")

    def unpaywall_fetch(_url):
        return json.dumps({
            "doi": "10.1234/openalex", "is_oa": False,
            "title": "OpenAlex repository study",
        }).encode()

    def openalex_fetch(url):
        if "api.openalex.org" in url:
            return json.dumps({
                "id": "https://openalex.org/W1",
                "doi": "https://doi.org/10.1234/openalex",
                "display_name": "OpenAlex repository study",
                "locations": [{
                    "id": "pmh:repository:item", "is_oa": True,
                    "license": "cc-by", "version": "acceptedVersion",
                    "pdf_url": "https://repository.test/openalex.pdf",
                    "source": {"type": "repository",
                               "display_name": "Institutional repository"},
                }],
            }).encode()
        return pdf

    result = run_extract(
        tmp_path, FakeExtractor([DRAFT]), fetch=None,
        oa_fetch=unpaywall_fetch, openalex_fetch=openalex_fetch,
        unpaywall_email="researcher@example.org", sleep=lambda _: None)
    assert result["studies_extracted"] == 1
    assert result["needs_fulltext"] == []
    resolution = result["fulltext_resolutions"][0]
    assert resolution["disposition"] == "openalex_oa_verified"
    index = json.loads((tmp_path / "fulltext" / "index.json").read_text())
    assert index["s_openalex01"]["source"] == "openalex_oa"
    assert index["s_openalex01"]["license"] == "cc-by"


def test_pmc_cloud_recovers_when_efetch_jats_has_no_body(tmp_path):
    (tmp_path / "studies").mkdir()
    study = Study(
        study_id="s_pmccloud01", venue_type=VenueType.peer_reviewed_journal,
        identifiers={"pmid": "40000031", "doi": "10.1234/pmc-cloud"},
        title="PMC Cloud recovery study", study_type="primary")
    write_md(study, tmp_path / "studies" / "s_pmccloud01.json", body="abstract")
    elink = (b'{"linksets":[{"linksetdbs":[{"dbto":"pmc",'
             b'"linkname":"pubmed_pmc","links":["12345"]}]}]}')
    empty_jats = (
        b'<article><front><article-meta>'
        b'<article-id pub-id-type="pmid">40000031</article-id>'
        b'<article-id pub-id-type="doi">10.1234/pmc-cloud</article-id>'
        b'<article-title>PMC Cloud recovery study</article-title>'
        b'</article-meta></front></article>')
    listing = (b'<ListBucketResult><CommonPrefixes>'
               b'<Prefix>PMC12345.1/</Prefix></CommonPrefixes></ListBucketResult>')
    metadata = {
        "pmcid": "PMC12345", "pmid": "40000031",
        "doi": "10.1234/pmc-cloud", "title": "PMC Cloud recovery study",
        "license_code": "CC BY", "is_pmc_openaccess": "yes",
        "text_url": "https://pmc-bucket.test/PMC12345.1.txt",
    }
    text = (b'PMC Cloud recovery study PMID 40000031 '
            b'DOI 10.1234/pmc-cloud Results HR 0.82')

    def pmc_fetch(url):
        return elink if "elink" in url else empty_jats

    def cloud_fetch(url):
        if "list-type=2" in url:
            return listing
        if "/metadata/" in url:
            return json.dumps(metadata).encode()
        return text

    result = run_extract(
        tmp_path, FakeExtractor([DRAFT]), fetch=pmc_fetch,
        pmc_cloud_fetch=cloud_fetch, sleep=lambda _: None)
    assert result["studies_extracted"] == 1
    assert result["needs_fulltext"] == []
    resolution = result["fulltext_resolutions"][0]
    assert resolution["disposition"] == "pmc_cloud_verified"
    index = json.loads((tmp_path / "fulltext" / "index.json").read_text())
    assert index["s_pmccloud01"]["source"] == "pmc_cloud"
    assert index["s_pmccloud01"]["license"] == "CC BY"


def test_reacquired_correct_xml_does_not_overwrite_legacy_and_forces_rerun(tmp_path):
    from living_evidence.tools.schema.models import Provenance
    from living_evidence.tools.state.ledger import SCHEMA_VERSION

    (tmp_path / "studies").mkdir(); (tmp_path / "fulltext").mkdir()
    study = Study(
        study_id="s_fix3333333", venue_type=VenueType.peer_reviewed_journal,
        identifiers={"pmid": "40000020"}, title="Correct study", study_type="primary",
        claims=["c_old"], extracted_schema_version=SCHEMA_VERSION,
        provenance=Provenance(fetched="full-text"))
    write_md(study, tmp_path / "studies" / "s_fix3333333.json", body="abstract")
    wrong = (b'<article><front><article-meta>'
             b'<article-id pub-id-type="pmid">99999999</article-id>'
             b'<article-title>Wrong study</article-title>'
             b'</article-meta></front><body><p>Wrong.</p></body></article>')
    legacy = tmp_path / "fulltext" / "s_fix3333333.xml"
    legacy.write_bytes(wrong)
    elink = b'{"linksets":[{"linksetdbs":[{"dbto":"pmc","linkname":"pubmed_pmc","links":["12000000"]}]}]}'
    correct = (b'<article><front><article-meta>'
               b'<article-id pub-id-type="pmid">40000020</article-id>'
               b'<article-id pub-id-type="pmc">PMC12000000</article-id>'
               b'<article-title>Correct study</article-title>'
               b'</article-meta></front><body><p>Correct HR 0.82.</p></body></article>')

    result = run_extract(
        tmp_path, FakeExtractor([DRAFT]),
        fetch=lambda url: elink if "elink" in url else correct,
        sleep=lambda _: None)

    assert result["studies_extracted"] == 1 and result["skipped"] == 0
    assert legacy.read_bytes() == wrong
    index = json.loads((tmp_path / "fulltext" / "index.json").read_text())
    promoted = tmp_path / "fulltext" / index["s_fix3333333"]["active_path"]
    assert promoted != legacy and promoted.read_bytes() == correct
    audit = result["fulltext_resolutions"][0]
    assert audit["newly_acquired"] is True
    assert [a["disposition"] for a in audit["attempts"]] == [
        "identity_mismatch", "identity_verified"]


def test_rejected_legacy_source_quarantines_prior_claims(tmp_path):
    (tmp_path / "studies").mkdir(); (tmp_path / "fulltext").mkdir()
    study = Study(study_id="s_qua4444444", venue_type=VenueType.peer_reviewed_journal,
                  identifiers={"pmid": "40000021"}, title="Expected study",
                  study_type="primary", claims=["c_badsource"])
    write_md(study, tmp_path / "studies" / "s_qua4444444.json", body="abstract")
    (tmp_path / "claims").mkdir()
    old_claim = tmp_path / "claims" / "c_badsource.json"
    old_claim.write_text('{"claim_id":"c_badsource","study_id":"s_qua4444444"}')
    wrong = (b'<article><front><article-meta>'
             b'<article-id pub-id-type="pmid">99999999</article-id>'
             b'<article-title>Wrong study</article-title>'
             b'</article-meta></front><body><p>Wrong.</p></body></article>')
    (tmp_path / "fulltext" / "s_qua4444444.xml").write_bytes(wrong)

    result = run_extract(tmp_path, FakeExtractor([DRAFT]), fetch=None)

    assert result["studies_extracted"] == 0
    assert result["source_identity_quarantined_claims"] == 1
    assert not old_claim.exists()
    updated = read_node(tmp_path / "studies" / "s_qua4444444.json")
    assert updated.claims == [] and updated.needs_review is True
    run_dir = tmp_path / "_audit" / "runs" / result["run_id"]
    saved = run_dir / "quarantine" / "source-identity" / "s_qua4444444" / "c_badsource.json"
    assert saved.exists() and b"c_badsource" in saved.read_bytes()
    assert result["fulltext_resolutions"][0]["quarantined_claim_ids"] == ["c_badsource"]


def test_source_quarantine_does_not_delete_claim_owned_by_another_study(tmp_path):
    from living_evidence.tools.schema.models import Claim, Facet

    (tmp_path / "studies").mkdir(); (tmp_path / "claims").mkdir()
    (tmp_path / "fulltext").mkdir()
    first = Study(
        study_id="s_a_crosslink", venue_type=VenueType.peer_reviewed_journal,
        identifiers={"pmid": "40000031"}, title="Expected study",
        study_type="primary", claims=["c_otherstudy"])
    second = Study(
        study_id="s_b_owner", venue_type=VenueType.peer_reviewed_journal,
        identifiers={}, title="Owner study", study_type="primary",
        claims=["c_otherstudy"])
    write_md(first, tmp_path / "studies" / "s_a_crosslink.json", body="abstract")
    write_md(second, tmp_path / "studies" / "s_b_owner.json", body="abstract")
    write_md(Claim(
        claim_id="c_otherstudy", study_id="s_b_owner", frame="PICO",
        population=Facet(label="p"), intervention=Facet(label="i"),
        outcome=Facet(label="o")),
        tmp_path / "claims" / "c_otherstudy.json")
    (tmp_path / "fulltext" / "s_a_crosslink.xml").write_bytes(
        b'<article><front><article-meta>'
        b'<article-id pub-id-type="pmid">99999999</article-id>'
        b'<article-title>Wrong study</article-title>'
        b'</article-meta></front><body><p>Wrong.</p></body></article>')

    result = run_extract(tmp_path, FakeExtractor([DRAFT]), fetch=None)

    assert result["source_identity_quarantined_claims"] == 0
    assert (tmp_path / "claims" / "c_otherstudy.json").exists()
    assert read_node(tmp_path / "studies" / "s_a_crosslink.json").claims == []
    assert read_node(tmp_path / "studies" / "s_b_owner.json").claims == ["c_otherstudy"]
    run_dir = tmp_path / "_audit" / "runs" / result["run_id"]
    manifest = json.loads((run_dir / "quarantine" / "source-identity" /
                           "s_a_crosslink" / "manifest.json").read_text())
    assert manifest["claims"][0]["ownership_mismatch"] is True
    assert manifest["claims"][0]["actual_study_id"] == "s_b_owner"


def test_stale_prune_does_not_delete_claim_owned_by_another_study(tmp_path):
    from living_evidence.tools.schema.models import Claim, Facet

    (tmp_path / "studies").mkdir(); (tmp_path / "claims").mkdir()
    (tmp_path / "fulltext").mkdir()
    first = Study(
        study_id="s_a_stale", venue_type=VenueType.peer_reviewed_journal,
        identifiers={}, title="Re-extracted study", study_type="primary",
        claims=["c_otherstale"])
    second = Study(
        study_id="s_b_staleowner", venue_type=VenueType.peer_reviewed_journal,
        identifiers={}, title="Owner study", study_type="primary",
        claims=["c_otherstale"])
    write_md(first, tmp_path / "studies" / "s_a_stale.json", body="abstract")
    write_md(second, tmp_path / "studies" / "s_b_staleowner.json", body="abstract")
    write_md(Claim(
        claim_id="c_otherstale", study_id="s_b_staleowner", frame="PICO",
        population=Facet(label="p"), intervention=Facet(label="i"),
        outcome=Facet(label="o")),
        tmp_path / "claims" / "c_otherstale.json")
    (tmp_path / "fulltext" / "s_a_stale.txt").write_text("manually supplied full text")

    result = run_extract(tmp_path, FakeExtractor([DRAFT]), fetch=None)

    assert result["studies_extracted"] == 1
    assert (tmp_path / "claims" / "c_otherstale.json").exists()
    assert read_node(tmp_path / "claims" / "c_otherstale.json").study_id == "s_b_staleowner"


def test_promoted_source_remains_pending_after_extractor_failure_and_retries(tmp_path):
    from living_evidence.tools.schema.models import Claim, Facet, Provenance
    from living_evidence.tools.state.ledger import SCHEMA_VERSION

    (tmp_path / "studies").mkdir(); (tmp_path / "claims").mkdir()
    study = Study(
        study_id="s_pen5555555", venue_type=VenueType.peer_reviewed_journal,
        identifiers={"pmid": "40000022"}, title="Pending study", study_type="primary",
        claims=["c_oldpending"], extracted_schema_version=SCHEMA_VERSION,
        provenance=Provenance(fetched="full-text"))
    write_md(study, tmp_path / "studies" / "s_pen5555555.json", body="abstract")
    write_md(Claim(claim_id="c_oldpending", study_id="s_pen5555555", frame="PICO",
                   population=Facet(label="p"), intervention=Facet(label="i"),
                   outcome=Facet(label="o")),
             tmp_path / "claims" / "c_oldpending.json")
    elink = b'{"linksets":[{"linksetdbs":[{"dbto":"pmc","linkname":"pubmed_pmc","links":["12200000"]}]}]}'
    correct = (b'<article><front><article-meta>'
               b'<article-id pub-id-type="pmid">40000022</article-id>'
               b'<article-id pub-id-type="pmc">PMC12200000</article-id>'
               b'<article-title>Pending study</article-title>'
               b'</article-meta></front><body><p>HR 0.82.</p></body></article>')

    class Down:
        def extract(self, *args, **kwargs):
            raise ExtractorUnreachable("temporary")

    first = run_extract(
        tmp_path, Down(), fetch=lambda url: elink if "elink" in url else correct,
        sleep=lambda _: None)
    index_path = tmp_path / "fulltext" / "index.json"
    assert first["extractor_unreachable"] == 1
    assert json.loads(index_path.read_text())["s_pen5555555"]["extraction_pending"] is True

    second = run_extract(tmp_path, FakeExtractor([DRAFT]), fetch=None)
    assert second["studies_extracted"] == 1 and second["skipped"] == 0
    assert second["fulltext_resolutions"][0]["requires_reextract"] is True
    provenance = second["fulltext_resolutions"][0]["attempts"][0]["indexed_provenance"]
    assert provenance["source"] == "pmc" and provenance["pmcid"] == "12200000"
    assert "PMC12200000" in provenance["source_url"]
    assert json.loads(index_path.read_text())["s_pen5555555"]["extraction_pending"] is False


def test_invalid_doi_download_is_preserved_but_never_promoted(tmp_path):
    (tmp_path / "studies").mkdir()
    study = Study(study_id="s_html666666", venue_type=VenueType.peer_reviewed_journal,
                  identifiers={"doi": "10.1234/html"}, title="HTML response",
                  study_type="primary")
    write_md(study, tmp_path / "studies" / "s_html666666.json", body="abstract")
    html = b"<html><body>not a pdf</body></html>"

    def fetch(url):
        if "api.unpaywall.org" in url:
            return json.dumps({
                "doi": "10.1234/html", "title": "HTML response", "is_oa": True,
                "best_oa_location": {"url_for_pdf": "https://x.test/not-pdf",
                                     "license": "cc-by"},
            }).encode()
        return html

    result = run_extract(tmp_path, FakeExtractor([DRAFT]), fetch=None,
                         oa_fetch=fetch, unpaywall_email="me@example.org")
    attempt = result["fulltext_resolutions"][0]["attempts"][-1]
    assert attempt["disposition"] == "invalid_fulltext"
    assert Path(attempt["candidate_path"]).read_bytes() == html
    assert not (tmp_path / "fulltext" / "index.json").exists()


def test_doi_pdf_with_no_extractable_text_is_invalid_not_identity_ambiguous(tmp_path):
    (tmp_path / "studies").mkdir()
    study = Study(
        study_id="s_blankpdf", venue_type=VenueType.peer_reviewed_journal,
        identifiers={"doi": "10.1234/blank"}, title="Blank PDF study",
        study_type="primary")
    write_md(study, tmp_path / "studies" / "s_blankpdf.json", body="abstract")
    blank_pdf = _pdf_with_text("")

    def fetch(url):
        if "api.unpaywall.org" in url:
            return json.dumps({
                "doi": "10.1234/blank", "title": "Blank PDF study", "is_oa": True,
                "best_oa_location": {"url_for_pdf": "https://x.test/blank.pdf",
                                     "license": "cc-by"},
            }).encode()
        return blank_pdf

    result = run_extract(
        tmp_path, FakeExtractor([DRAFT]), fetch=None, oa_fetch=fetch,
        unpaywall_email="me@example.org")

    attempt = result["fulltext_resolutions"][0]["attempts"][-1]
    assert attempt["disposition"] == "invalid_fulltext"
    assert attempt["error"] == "empty rendered text"
    assert result["needs_fulltext"][0]["disposition"] == "invalid_fulltext"


def test_fulltext_index_cannot_escape_store(tmp_path):
    from living_evidence.tools.pipeline.extract_run import local_fulltext

    (tmp_path / "studies").mkdir(); (tmp_path / "fulltext").mkdir()
    study = Study(study_id="s_idx7777777", venue_type=VenueType.peer_reviewed_journal,
                  identifiers={"pmid": "40000023"}, title="Indexed study",
                  study_type="primary")
    outside = tmp_path / "outside.txt"
    outside.write_text("SECRET OUTSIDE SOURCE")
    (tmp_path / "fulltext" / "index.json").write_text(json.dumps({
        "s_idx7777777": {"active_path": "../outside.txt"},
    }))
    assert local_fulltext(tmp_path / "fulltext", study.study_id, study=study) is None


def test_invalid_index_path_quarantines_owned_prior_claims_and_never_falls_back(tmp_path):
    from living_evidence.tools.schema.models import Claim, Facet

    (tmp_path / "studies").mkdir(); (tmp_path / "claims").mkdir()
    (tmp_path / "fulltext").mkdir()
    study = Study(
        study_id="s_idxescape", venue_type=VenueType.peer_reviewed_journal,
        identifiers={"pmid": "40000032"}, title="Indexed study",
        study_type="primary", claims=["c_idxescape"])
    write_md(study, tmp_path / "studies" / "s_idxescape.json", body="abstract")
    write_md(Claim(
        claim_id="c_idxescape", study_id="s_idxescape", frame="PICO",
        population=Facet(label="p"), intervention=Facet(label="i"),
        outcome=Facet(label="o")),
        tmp_path / "claims" / "c_idxescape.json")
    (tmp_path / "outside.txt").write_text("PMID: 40000032 Indexed study")
    # This tempting legacy fallback must not hide the broken active pointer.
    (tmp_path / "fulltext" / "s_idxescape.txt").write_text(
        "PMID: 40000032 Indexed study")
    (tmp_path / "fulltext" / "index.json").write_text(json.dumps({
        "s_idxescape": {"active_path": "../outside.txt", "sha256": "x"},
    }))

    result = run_extract(tmp_path, FakeExtractor([DRAFT]), fetch=None)

    attempt = result["fulltext_resolutions"][0]["attempts"][0]
    assert attempt["error"] == "active_path_outside_fulltext"
    assert result["studies_extracted"] == 0
    assert result["source_identity_quarantined_claims"] == 1
    assert not (tmp_path / "claims" / "c_idxescape.json").exists()


def test_corrupt_fulltext_index_blocks_without_quarantining_or_legacy_fallback(tmp_path):
    from living_evidence.tools.schema.models import Claim, Facet

    (tmp_path / "studies").mkdir(); (tmp_path / "claims").mkdir()
    (tmp_path / "fulltext").mkdir()
    study = Study(
        study_id="s_idxcorrupt", venue_type=VenueType.peer_reviewed_journal,
        identifiers={}, title="Indexed study", study_type="primary",
        claims=["c_idxcorrupt"])
    write_md(study, tmp_path / "studies" / "s_idxcorrupt.json", body="abstract")
    write_md(Claim(
        claim_id="c_idxcorrupt", study_id="s_idxcorrupt", frame="PICO",
        population=Facet(label="p"), intervention=Facet(label="i"),
        outcome=Facet(label="o")),
        tmp_path / "claims" / "c_idxcorrupt.json")
    (tmp_path / "fulltext" / "s_idxcorrupt.txt").write_text("legacy fallback")
    (tmp_path / "fulltext" / "index.json").write_text("{broken")

    result = run_extract(tmp_path, FakeExtractor([DRAFT]), fetch=None)

    assert result["studies_extracted"] == 0
    assert len(result["fulltext_errors"]) == 1
    assert result["source_identity_quarantined_claims"] == 0
    assert (tmp_path / "claims" / "c_idxcorrupt.json").exists()


def test_tampered_indexed_source_is_rejected_and_prior_claims_quarantined(tmp_path):
    import hashlib

    (tmp_path / "studies").mkdir(); (tmp_path / "claims").mkdir()
    version_dir = tmp_path / "fulltext" / "versions" / "s_hash888888"
    version_dir.mkdir(parents=True)
    study = Study(study_id="s_hash888888", venue_type=VenueType.peer_reviewed_journal,
                  identifiers={"doi": "10.1234/hash"}, title="Hash study",
                  study_type="primary", claims=["c_hashold"])
    write_md(study, tmp_path / "studies" / "s_hash888888.json", body="abstract")
    old_claim = tmp_path / "claims" / "c_hashold.json"
    old_claim.write_text('{"claim_id":"c_hashold","study_id":"s_hash888888"}')
    source = version_dir / "old.txt"
    original = b"DOI: 10.1234/hash original evidence"
    source.write_bytes(original)
    (tmp_path / "fulltext" / "index.json").write_text(json.dumps({
        "s_hash888888": {
            "active_path": "versions/s_hash888888/old.txt",
            "sha256": hashlib.sha256(original).hexdigest(),
            "extraction_pending": False,
        },
    }))
    source.write_bytes(b"DOI: 10.1234/hash altered evidence")

    result = run_extract(tmp_path, FakeExtractor([DRAFT]), fetch=None)
    attempt = result["fulltext_resolutions"][0]["attempts"][0]
    assert attempt["error"] == "content_hash_mismatch"
    assert result["source_identity_quarantined_claims"] == 1
    assert not old_claim.exists()


def test_identity_verified_but_empty_pmc_document_is_invalid(tmp_path):
    (tmp_path / "studies").mkdir()
    _mkstudy(tmp_path, "s_empty999999", "40000024", "Empty article")
    elink = b'{"linksets":[{"linksetdbs":[{"dbto":"pmc","linkname":"pubmed_pmc","links":["12400000"]}]}]}'
    empty = (b'<article><front><article-meta>'
             b'<article-id pub-id-type="pmid">40000024</article-id>'
             b'<article-title>Empty article</article-title>'
             b'</article-meta></front><body/></article>')
    result = run_extract(
        tmp_path, FakeExtractor([DRAFT]),
        fetch=lambda url: elink if "elink" in url else empty,
        sleep=lambda _: None)
    assert result["studies_extracted"] == 0
    assert result["needs_fulltext"][0]["disposition"] == "invalid_fulltext"
    attempt = result["fulltext_resolutions"][0]["attempts"][-1]
    assert attempt["error"] == "missing_body_content"
    assert not (tmp_path / "fulltext" / "index.json").exists()


def test_verifier_flags_mismatch(tmp_path):
    from living_evidence.tools.extract.verifier import FakeVerifier
    (tmp_path / "studies").mkdir(); (tmp_path / "fulltext").mkdir()
    _mkstudy(tmp_path, "s_vvv1111111", "40000010", "x")
    (tmp_path / "fulltext" / "s_vvv1111111.txt").write_text("full text")
    vf = FakeVerifier(default={"status": "mismatch", "reason": "Table 3 = 2.50", "source_value": "2.50"})
    r = run_extract(tmp_path, FakeExtractor([DRAFT]), fetch=None, verifier=vf)
    assert r["verify_mismatches"] == 1 and r["flagged_claims"] >= 1
    c = read_node(list((tmp_path / "claims").glob("c_*.json"))[0])
    assert c.extraction_check.status == "mismatch"
    assert "2.50" in (c.extraction_check.note or "")
    assert c.needs_review is True and any("verify:" in x for x in c.review_reasons)


def test_verifier_verified_no_flag(tmp_path):
    from living_evidence.tools.extract.verifier import FakeVerifier
    (tmp_path / "studies").mkdir(); (tmp_path / "fulltext").mkdir()
    _mkstudy(tmp_path, "s_vvv2222222", "40000011", "x")
    # the paper prints the claim's interval: a verified claim whose interval is printed
    # nowhere is not passed (tests/test_printed_interval_rule.py)
    (tmp_path / "fulltext" / "s_vvv2222222.txt").write_text("full text: HR 0.82 (95% CI 0.71-0.95)")
    vf = FakeVerifier(default={"status": "verified", "reason": "grounded", "source_value": None})
    r = run_extract(tmp_path, FakeExtractor([DRAFT]), fetch=None, verifier=vf)
    assert r["verify_mismatches"] == 0
    c = read_node(list((tmp_path / "claims").glob("c_*.json"))[0])
    assert c.extraction_check.status == "verified" and c.needs_review is False


def test_verifier_unreachable_marks_technical_failure_for_review(tmp_path):
    from living_evidence.tools.extract.verifier import VerifierUnreachable
    (tmp_path / "studies").mkdir(); (tmp_path / "fulltext").mkdir()
    _mkstudy(tmp_path, "s_vvv3333333", "40000012", "x")
    (tmp_path / "fulltext" / "s_vvv3333333.txt").write_text("full text")
    class Down:
        def verify(self, *a):
            raise VerifierUnreachable(
                "down", backend="openrouter", model="model-x", attempts=2,
                failure_type="network_error",
                call_trace=[{"attempt": 1, "outcome": "network_error",
                             "raw_response": None}],
            )
    r = run_extract(tmp_path, FakeExtractor([DRAFT]), fetch=None, verifier=Down())
    assert r["verify_mismatches"] == 0
    assert r["verifier_technical_failures"] == 1
    assert r["verification_attempted"] == 1
    assert r["verification_evaluable"] == 0
    assert r["verification_accuracy_denominator"] == 0
    assert r["verification_attempted"] == sum(r["verification_status_counts"].values())
    c = read_node(list((tmp_path / "claims").glob("c_*.json"))[0])
    assert c.extraction_check.status == "technical_failure" and c.needs_review is True
    assert c.extraction_check.backend == "openrouter"
    assert c.extraction_check.model == "model-x" and c.extraction_check.attempts == 2
    assert c.extraction_check.failure_type == "network_error"
    assert c.extraction_check.checked_at is not None
    assert c.extraction_check.call_trace[0]["outcome"] == "network_error"
    assert any("technical_failure" in reason for reason in c.review_reasons)


def test_invalid_verifier_status_is_a_technical_failure(tmp_path):
    from living_evidence.tools.extract.verifier import FakeVerifier
    (tmp_path / "studies").mkdir(); (tmp_path / "fulltext").mkdir()
    _mkstudy(tmp_path, "s_vvv4444444", "40000014", "x")
    (tmp_path / "fulltext" / "s_vvv4444444.txt").write_text("full text")
    vf = FakeVerifier(default={"status": "unverified", "reason": "bad adapter"})
    r = run_extract(tmp_path, FakeExtractor([DRAFT]), fetch=None, verifier=vf)
    c = read_node(next((tmp_path / "claims").glob("c_*.json")))
    assert r["verifier_technical_failures"] == 1
    assert r["verification_evaluable"] == 0
    assert c.extraction_check.status == "technical_failure"
    assert c.extraction_check.failure_type == "invalid_verdict"
    assert c.needs_review is True
    assert r["verification_attempted"] == sum(r["verification_status_counts"].values())


def test_claim_id_collision_preserves_both_claim_files(tmp_path):
    (tmp_path / "studies").mkdir(); (tmp_path / "fulltext").mkdir()
    _mkstudy(tmp_path, "s_col1111111", "40000013", "x")
    (tmp_path / "fulltext" / "s_col1111111.txt").write_text("full text")
    second = {**DRAFT, "finding": {"effect": "HR", "value": 0.91,
                                    "ci": [0.80, 1.03], "quote": "HR 0.91"}}
    r = run_extract(tmp_path, FakeExtractor([DRAFT, second]), fetch=None)
    claims = [read_node(path) for path in (tmp_path / "claims").glob("c_*.json")]
    assert r["claims"] == 2 and len(claims) == 2
    assert r["claim_id_collision_claims"] == 2
    assert len({claim.claim_id for claim in claims}) == 2
    assert all(claim.needs_review for claim in claims)
    run_dir = tmp_path / "_audit" / "runs" / r["run_id"]
    quarantine = json.loads((run_dir / "quarantine" / "s_col1111111.json").read_text())
    assert quarantine[0]["disposition"] == "differing_quarantined"
    assert json.loads((run_dir / "store-integrity.json").read_text())["status"] == "pass"


def test_identical_claim_drafts_merge_before_persistence(tmp_path):
    (tmp_path / "studies").mkdir(); (tmp_path / "fulltext").mkdir()
    _mkstudy(tmp_path, "s_dup1111111", "40000015", "x")
    (tmp_path / "fulltext" / "s_dup1111111.txt").write_text("full text")
    r = run_extract(tmp_path, FakeExtractor([DRAFT, dict(DRAFT)]), fetch=None)
    assert r["claims"] == 1
    assert r["claim_id_identical_merged"] == 1
    assert len(list((tmp_path / "claims").glob("c_*.json"))) == 1
    run_dir = tmp_path / "_audit" / "runs" / r["run_id"]
    audit = json.loads((run_dir / "quarantine" / "s_dup1111111.json").read_text())
    assert audit[0]["disposition"] == "identical_merged"


def test_store_integrity_reports_duplicate_claim_links(tmp_path):
    """A legacy last-write-wins store can contain one file but repeated links."""
    from living_evidence.tools.extract.claims import build_claims
    from living_evidence.tools.pipeline.extract_run import _store_integrity

    (tmp_path / "studies").mkdir()
    (tmp_path / "claims").mkdir()
    _mkstudy(tmp_path, "s_dup2222222", "40000016", "x")
    claim = build_claims("s_dup2222222", [DRAFT])[0]
    write_md(claim, tmp_path / "claims" / f"{claim.claim_id}.json")
    study_path = tmp_path / "studies" / "s_dup2222222.json"
    study = read_node(study_path)
    write_md(study.model_copy(update={
        "claims": [claim.claim_id, claim.claim_id],
    }), study_path)

    result = _store_integrity(tmp_path)

    assert result["status"] == "fail"
    assert {
        "study_id": "s_dup2222222",
        "claim_id": claim.claim_id,
        "occurrences": 2,
        "error": "duplicate_claim_link",
    } in result["errors"]
