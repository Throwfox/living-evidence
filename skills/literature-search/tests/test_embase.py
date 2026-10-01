from pathlib import Path

import pytest

from lit_search.http import AuthError, HttpError
from lit_search.sources import embase

FIXTURE = (Path(__file__).parent / "fixtures" / "embase_search_page.xml").read_text(encoding="utf-8")


def test_parse_search_xml_full_record():
    rec = embase.parse_search_xml(FIXTURE)[0]
    assert rec == {
        "paper_id": "EMBASE:2021042841",
        "title": "Semaglutide and cancer risk: a target trial emulation",
        "abstract": "First paragraph. Second paragraph.",
        "authors": ["Guimaraes L.C.", "Souza P."],
        "year": 2023,
        "journal": "Nature Communications",
        "doi": "10.1038/s41467-023-35928-z",
        "pmid": "36639383",
        "pub_type": "ar",
        "source": "embase",
        "round": 1,
    }


def test_parse_search_xml_sparse_record():
    rec = embase.parse_search_xml(FIXTURE, round_=2)[1]
    assert rec["paper_id"] == "EMBASE:2030000001"
    assert rec["abstract"] is None
    assert rec["pmid"] is None
    assert rec["doi"] is None
    assert rec["year"] == 2024          # falls back to publicationdate/year
    assert rec["pub_type"] == "cp"
    assert rec["round"] == 2


def test_parse_search_xml_empty_dataset():
    assert embase.parse_search_xml("<bibdataset/>") == []


def _page(n_records: int, start_pui: int) -> str:
    items = "".join(
        f'<item><bibrecord><item-info><itemidlist><itemid idtype="PUI">{start_pui + i}</itemid>'
        f'</itemidlist></item-info><head><citation-title><titletext>T{start_pui + i}</titletext>'
        f'</citation-title></head></bibrecord></item>'
        for i in range(n_records)
    )
    return f"<bibdataset>{items}</bibdataset>"


def test_search_sends_auth_headers_and_1_based_start():
    seen = []

    def get_text(url, params, headers):
        seen.append((url, dict(params), dict(headers)))
        return _page(2, 100)

    recs = embase.search("'semaglutide'/exp", get_text, api_key="K", insttoken="T",
                         max_results=500, sleep=lambda s: None)
    assert len(recs) == 2
    url, params, headers = seen[0]
    assert url == embase.SEARCH_URL
    assert params == {"query": "'semaglutide'/exp", "start": 1, "count": 200}
    assert headers == {"X-ELS-APIKey": "K", "X-ELS-Insttoken": "T", "Accept": "application/daas-xml"}


def test_search_omits_insttoken_header_when_absent():
    seen = []

    def get_text(url, params, headers):
        seen.append(dict(headers))
        return _page(1, 0)

    embase.search("q", get_text, api_key="K", sleep=lambda s: None)
    assert seen == [{"X-ELS-APIKey": "K", "Accept": "application/daas-xml"}]


def test_search_paginates_until_short_page():
    pages = {1: _page(200, 0), 201: _page(200, 200), 401: _page(5, 400)}
    starts = []

    def get_text(url, params, headers):
        starts.append(params["start"])
        return pages[params["start"]]

    recs = embase.search("q", get_text, api_key="K", max_results=1000, sleep=lambda s: None)
    assert starts == [1, 201, 401]
    assert len(recs) == 405
    assert len({r["paper_id"] for r in recs}) == 405


def test_search_respects_max_results():
    def get_text(url, params, headers):
        return _page(params["count"], params["start"])

    recs = embase.search("q", get_text, api_key="K", max_results=250, sleep=lambda s: None)
    assert len(recs) == 250


def test_search_without_key_raises_auth_error_before_any_request():
    def get_text(url, params, headers):
        raise AssertionError("must not be called")

    with pytest.raises(AuthError):
        embase.search("q", get_text, api_key="", sleep=lambda s: None)


def test_search_maps_403_to_auth_error():
    def get_text(url, params, headers):
        raise HttpError(403, "not entitled")

    with pytest.raises(AuthError):
        embase.search("q", get_text, api_key="K", sleep=lambda s: None)


def test_parse_ris_uses_shared_parser(tmp_path):
    p = tmp_path / "embase.ris"
    p.write_text("TY  - JOUR\nTI  - An Embase Title\nAB  - Abs.\nAU  - Doe J\nPY  - 2023\n"
                 "JO  - Some Journal\nAN  - 12345\nDO  - 10.1/abc\nER  -\n", encoding="utf-8")
    [rec] = embase.parse_ris(str(p))
    assert rec["paper_id"] == "EMBASE:12345"
    assert rec["year"] == 2023
    assert rec["doi"] == "10.1/abc"
    assert rec["source"] == "embase"
