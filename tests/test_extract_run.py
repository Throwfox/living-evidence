from pathlib import Path
from living_evidence.tools.pipeline.extract_run import run_extract
from living_evidence.tools.extract.extractor import FakeExtractor, ExtractorUnreachable
from living_evidence.tools.schema.mdio import write_md, read_md, read_node
from living_evidence.tools.schema.models import Study, VenueType

DRAFT = {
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


def test_pmc_fulltext_persisted_as_raw_xml(tmp_path):
    (tmp_path / "studies").mkdir()
    _mkstudy(tmp_path, "s_fff6666666", "40000006", "PMC study")
    ELINK = b'{"linksets":[{"linksetdbs":[{"links":["10600001"]}]}]}'
    JATS = b'<pmc-articleset><article><front><article-meta><article-title>T</article-title>'\
           b'<abstract><p>Body sentence about HR 0.5.</p></abstract></article-meta></front>'\
           b'<body><sec><p>Results: HR 0.5.</p></sec></body></article></pmc-articleset>'
    def fetch(url):
        return ELINK if "elink" in url else JATS
    r = run_extract(tmp_path, FakeExtractor([DRAFT]), fetch=fetch, sleep=lambda s: None)
    assert r["studies_extracted"] == 1
    saved = tmp_path / "fulltext" / "s_fff6666666.xml"   # raw XML, lossless
    assert saved.exists() and b"<body>" in saved.read_bytes()


def test_pmcid_stamped_on_study(tmp_path):
    (tmp_path / "studies").mkdir()
    _mkstudy(tmp_path, "s_ggg7777777", "40000007", "PMC study")
    ELINK = b'{"linksets":[{"linksetdbs":[{"links":["10700001"]}]}]}'
    JATS = (b'<pmc-articleset><article><front><article-meta>'
            b'<article-title>T</article-title><abstract><p>HR 0.5.</p></abstract>'
            b'</article-meta></front><body><sec><p>Results: HR 0.5.</p></sec></body>'
            b'</article></pmc-articleset>')
    def fetch(url):
        return ELINK if "elink" in url else JATS
    run_extract(tmp_path, FakeExtractor([DRAFT]), fetch=fetch, sleep=lambda s: None)
    s = read_node(tmp_path / "studies" / "s_ggg7777777.json")
    assert s.identifiers.get("pmcid") == "10700001"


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
    (tmp_path / "fulltext" / "s_vvv2222222.txt").write_text("full text")
    vf = FakeVerifier(default={"status": "verified", "reason": "grounded", "source_value": None})
    r = run_extract(tmp_path, FakeExtractor([DRAFT]), fetch=None, verifier=vf)
    assert r["verify_mismatches"] == 0
    c = read_node(list((tmp_path / "claims").glob("c_*.json"))[0])
    assert c.extraction_check.status == "verified" and c.needs_review is False


def test_verifier_unreachable_marks_unverified_no_flag(tmp_path):
    from living_evidence.tools.extract.verifier import VerifierUnreachable
    (tmp_path / "studies").mkdir(); (tmp_path / "fulltext").mkdir()
    _mkstudy(tmp_path, "s_vvv3333333", "40000012", "x")
    (tmp_path / "fulltext" / "s_vvv3333333.txt").write_text("full text")
    class Down:
        def verify(self, *a): raise VerifierUnreachable("down")
    r = run_extract(tmp_path, FakeExtractor([DRAFT]), fetch=None, verifier=Down())
    assert r["verify_mismatches"] == 0
    c = read_node(list((tmp_path / "claims").glob("c_*.json"))[0])
    assert c.extraction_check.status == "unverified" and c.needs_review is False
