import json

import pytest

from lit_search.http import AuthError, HttpError
from lit_search.sources import wos

# Shape matches a live Starter API hit (probed 2026-10-05), trimmed to used fields.
HIT = {
    "uid": "WOS:000123456700001",
    "title": "GLP-1 RA and cancer: a cohort study",
    "types": ["Article"],
    "sourceTypes": ["Article"],
    "source": {"sourceTitle": "DIABETES CARE", "publishYear": 2024, "publishMonth": "JAN"},
    "names": {"authors": [{"displayName": "Doe, Jane", "wosStandard": "Doe, J"}, {"wosStandard": "Roe, K"}]},
    "identifiers": {"doi": "10.2337/dc24-0001", "issn": "0149-5992", "pmid": "38000001"},
}


def test_parse_starter_hits():
    [rec] = wos.parse_starter_hits({"hits": [HIT]})
    assert rec == {
        "paper_id": "WOS:000123456700001",
        "title": "GLP-1 RA and cancer: a cohort study",
        "abstract": None,
        "authors": ["Doe, Jane", "Roe, K"],
        "year": 2024,
        "journal": "DIABETES CARE",
        "doi": "10.2337/dc24-0001",
        "pmid": "38000001",
        "pub_type": "Article",
        "source": "wos",
        "round": 1,
    }


def test_parse_starter_hits_prefixes_bare_uid_and_tolerates_missing_fields():
    [rec] = wos.parse_starter_hits({"hits": [{"uid": "000999"}]})
    assert rec["paper_id"] == "WOS:000999"
    assert rec["doi"] is None and rec["pmid"] is None and rec["year"] is None
    assert rec["authors"] == [] and rec["pub_type"] is None


def _resp(n, total):
    return {"metadata": {"total": total}, "hits": [{"uid": f"WOS:{i}"} for i in range(n)]}


def test_search_sends_key_and_pages_by_page_number():
    seen = []
    pages = {1: _resp(50, 120), 2: _resp(50, 120), 3: _resp(20, 120)}

    def get_json(url, params, headers):
        seen.append((url, dict(params), dict(headers)))
        return pages[params["page"]]

    recs = wos.search("TS=(semaglutide)", get_json, api_key="K", max_results=500, sleep=lambda s: None)
    assert len(recs) == 120
    assert [p["page"] for _, p, _ in seen] == [1, 2, 3]
    url, params, headers = seen[0]
    assert url == wos.STARTER_URL
    assert params == {"q": "TS=(semaglutide)", "db": "WOS", "limit": 50, "page": 1}
    assert headers == {"X-ApiKey": "K", "Accept": "application/json"}


def test_search_truncates_to_max_results():
    def get_json(url, params, headers):
        return _resp(50, 10_000)

    assert len(wos.search("q", get_json, api_key="K", max_results=75, sleep=lambda s: None)) == 75


def test_search_without_key_raises_before_request():
    def get_json(url, params, headers):
        raise AssertionError("must not be called")

    with pytest.raises(AuthError):
        wos.search("q", get_json, api_key="", sleep=lambda s: None)


def test_search_maps_401_to_auth_error():
    def get_json(url, params, headers):
        raise HttpError(401)

    with pytest.raises(AuthError):
        wos.search("q", get_json, api_key="K", sleep=lambda s: None)


def test_parse_export_ris_reads_accession_from_AN(tmp_path):
    p = tmp_path / "savedrecs.ris"
    p.write_text("TY  - JOUR\nAU  - Doe, J\nTI  - WoS RIS title\nT2  - DIABETES CARE\nPY  - 2023\n"
                 "DO  - 10.1/xyz\nAN  - WOS:000111222300001\nER  -\n", encoding="utf-8")
    [rec] = wos.parse_export(str(p))
    assert rec["paper_id"] == "WOS:000111222300001"   # was "" before this change
    assert rec["journal"] == "DIABETES CARE"
    assert rec["doi"] == "10.1/xyz"
    assert rec["year"] == 2023


def test_parse_export_ris_still_accepts_UT(tmp_path):
    p = tmp_path / "x.ris"
    p.write_text("TY  - JOUR\nTI  - T\nUT  - 000555\nER  -\n", encoding="utf-8")
    assert wos.parse_export(str(p))[0]["paper_id"] == "WOS:000555"


def test_parse_export_json(tmp_path):
    p = tmp_path / "wos_export.json"
    p.write_text(json.dumps([{"UT": "000123456700001", "TI": "A WoS Title", "AB": "abc",
                              "PY": "2022", "SO": "J Foo", "DI": "10.9/q", "PM": "123"}]))
    [rec] = wos.parse_export(str(p))
    assert rec["paper_id"] == "WOS:000123456700001"
    assert rec["abstract"] == "abc" and rec["doi"] == "10.9/q" and rec["pmid"] == "123"
