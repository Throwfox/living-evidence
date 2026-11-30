from living_evidence.tools.sources.pmc import (
    pmcid_for_pmid, jats_to_text, fetch_pmc_fulltext, fetch_pmc_xml,
)
import urllib.error

ELINK_JSON = b'''{"linksets":[{"dbfrom":"pubmed","linksetdbs":[
 {"dbto":"pmc","linkname":"pubmed_pmc","links":["10500001"]}]}]}'''
ELINK_EMPTY = b'{"linksets":[{"dbfrom":"pubmed","linksetdbs":[]}]}'

JATS = b'''<?xml version="1.0"?>
<pmc-articleset><article>
 <front><article-meta>
  <article-title>GLP-1 RA and colorectal cancer: a cohort</article-title>
  <abstract><p>We assessed CRC incidence.</p><p>Methods were preregistered.</p></abstract>
 </article-meta></front>
 <body>
  <sec><title>Results</title><p>HR was 0.82 (95% CI 0.71-0.95).</p></sec>
  <sec><title>Discussion</title><p>GLP-1 RA was protective.</p></sec>
 </body>
</article></pmc-articleset>'''


def test_pmcid_for_pmid_parses_link():
    assert pmcid_for_pmid("40000001", fetch=lambda u: ELINK_JSON) == "10500001"


def test_pmcid_for_pmid_none_when_no_link():
    assert pmcid_for_pmid("40000001", fetch=lambda u: ELINK_EMPTY) is None


def test_pmcid_for_pmid_ignores_reference_links():
    references_only = b'''{"linksets":[{"dbfrom":"pubmed","linksetdbs":[
     {"dbto":"pmc","linkname":"pubmed_pmc_refs","links":["13538808"]}]}]}'''
    seen = []

    def fetch(url):
        seen.append(url)
        return references_only

    assert pmcid_for_pmid("41123105", fetch=fetch) is None
    assert "linkname=pubmed_pmc" in seen[0]


def test_jats_to_text_flattens_title_abstract_body():
    t = jats_to_text(JATS)
    assert "colorectal cancer: a cohort" in t
    assert "We assessed CRC incidence." in t
    assert "HR was 0.82 (95% CI 0.71-0.95)." in t
    assert "Results" in t and "Discussion" in t


def test_fetch_pmc_fulltext_happy_path():
    def fetch(url):
        return ELINK_JSON if "elink" in url else JATS
    text, pmcid = fetch_pmc_fulltext("40000001", fetch=fetch)
    assert pmcid == "10500001"
    assert "HR was 0.82" in text


def test_fetch_pmc_fulltext_no_pmc_link_returns_none():
    text, pmcid = fetch_pmc_fulltext("40000001", fetch=lambda u: ELINK_EMPTY)
    assert text is None and pmcid is None


def test_fetch_retry_recovers_after_transient_errors():
    from living_evidence.tools.sources.pmc import pmcid_for_pmid
    calls = {"n": 0}
    def flaky(url):
        calls["n"] += 1
        if calls["n"] < 3:
            raise OSError("HTTP 429 rate limited")
        return ELINK_JSON
    slept = []
    pmcid = pmcid_for_pmid("40000001", fetch=flaky, sleep=lambda s: slept.append(s))
    assert pmcid == "10500001"
    assert calls["n"] == 3 and len(slept) == 2  # backed off twice


def test_fetch_retry_persistent_raises_transient_error():
    from living_evidence.tools.sources.pmc import pmcid_for_pmid, PmcTransientError
    import pytest
    def always_429(url):
        raise OSError("HTTP 429")
    with pytest.raises(PmcTransientError):
        pmcid_for_pmid("40000001", fetch=always_429, sleep=lambda s: None)


def test_empty_linkset_is_none_not_transient():
    from living_evidence.tools.sources.pmc import pmcid_for_pmid
    # A successful fetch with no PMC link -> None (genuine), never raises.
    assert pmcid_for_pmid("40000001", fetch=lambda u: ELINK_EMPTY, sleep=lambda s: None) is None


def test_malformed_json_is_transient_then_recovers():
    # NCBI throttle returns HTTP 200 with malformed JSON — must be retried, not
    # read as 'no PMC link'.
    from living_evidence.tools.sources.pmc import pmcid_for_pmid
    calls = {"n": 0}
    def flaky(url):
        calls["n"] += 1
        return b'{bad json control\x01char' if calls["n"] < 3 else ELINK_JSON
    pmcid = pmcid_for_pmid("40000001", fetch=flaky, sleep=lambda s: None)
    assert pmcid == "10500001" and calls["n"] == 3


def test_persistent_malformed_json_raises_transient():
    from living_evidence.tools.sources.pmc import pmcid_for_pmid, PmcTransientError
    import pytest
    with pytest.raises(PmcTransientError):
        pmcid_for_pmid("40000001", fetch=lambda u: b'{bad', sleep=lambda s: None)


def test_non_object_elink_json_is_retried_as_transient():
    from living_evidence.tools.sources.pmc import PmcTransientError
    import pytest
    calls = {"n": 0}

    def invalid(_):
        calls["n"] += 1
        return b"[]"

    with pytest.raises(PmcTransientError, match="JSON object"):
        pmcid_for_pmid("40000001", fetch=invalid, sleep=lambda _: None)
    assert calls["n"] == 4


def test_missing_linksets_is_not_mistaken_for_genuine_no_link():
    from living_evidence.tools.sources.pmc import PmcTransientError
    import pytest
    calls = {"n": 0}

    def invalid(_):
        calls["n"] += 1
        return b'{"warning":"temporary backend response"}'

    with pytest.raises(PmcTransientError, match="missing linksets"):
        pmcid_for_pmid("40000001", fetch=invalid, sleep=lambda _: None)
    assert calls["n"] == 4


JATS_TABLE = b'''<pmc-articleset><article xmlns:xlink="http://www.w3.org/1999/xlink">
 <front><article-meta><article-title>T</article-title>
  <abstract><p>Abstract.</p></abstract></article-meta></front>
 <body>
  <sec><title>Results</title><p>See table.</p>
   <table-wrap><label>Table 1</label><caption><p>Hazard ratios by site.</p></caption>
    <table><thead><tr><th>Site</th><th>HR</th><th>95% CI</th></tr></thead>
     <tbody><tr><td>Breast</td><td>0.78</td><td>0.65-0.93</td></tr></tbody></table>
   </table-wrap>
   <fig><label>Fig 1</label><caption><p>Kaplan-Meier curve.</p></caption>
    <graphic xlink:href="img1.jpg"/></fig>
  </sec>
 </body></article></pmc-articleset>'''


def test_jats_to_text_includes_tables_and_captions():
    from living_evidence.tools.sources.pmc import jats_to_text
    t = jats_to_text(JATS_TABLE)
    assert "Table 1" in t and "Hazard ratios by site." in t
    assert "Breast | 0.78 | 0.65-0.93" in t      # table row flattened
    assert "Site | HR | 95% CI" in t              # header row
    assert "Fig 1" in t and "Kaplan-Meier curve." in t  # figure caption kept


def test_jats_to_text_preserves_floats_outside_body_without_duplicating_body_tables():
    external = JATS_TABLE.replace(
        b"</body>", b'</body><floats-group><table-wrap><label>Table 2</label>'
        b'<table><tr><th>Outcome</th><th>HR</th></tr>'
        b'<tr><td>Thyroid</td><td>0.83</td></tr></table></table-wrap>'
        b'<fig><label>Fig 2</label><caption><p>External curve.</p></caption></fig>'
        b'</floats-group>')
    text = jats_to_text(external)
    assert text.count("Breast | 0.78 | 0.65-0.93") == 1
    assert text.count("Thyroid | 0.83") == 1
    assert "Outcome | HR" in text and "Fig 2 External curve." in text


def test_fetch_pmc_xml_returns_raw_bytes():
    from living_evidence.tools.sources.pmc import fetch_pmc_xml
    def fetch(url):
        return ELINK_JSON if "elink" in url else JATS
    xml, pmcid = fetch_pmc_xml("40000001", fetch=fetch)
    assert pmcid == "10500001" and b"<body>" in xml


def test_fetch_pmc_xml_retries_rejected_api_key_without_key_and_audits():
    seen = []
    audit = {}

    def fetch(url):
        seen.append(url)
        if "api_key=" in url:
            raise urllib.error.HTTPError(url, 400, "bad key", {}, None)
        return ELINK_JSON if "elink" in url else JATS

    xml, pmcid = fetch_pmc_xml(
        "40000001", fetch=fetch, api_key="invalid", audit=audit,
        sleep=lambda _: None)

    assert pmcid == "10500001" and xml == JATS
    assert audit["api_key_fallback_used"] is True
    assert audit["api_key_fallback_statuses"] == [400, 400]
    assert sum("api_key=" in url for url in seen) == 2
    assert sum("api_key=" not in url for url in seen) == 2


def test_fetch_pmc_xml_tries_all_links_and_selects_embedded_exact_pmid():
    links = (b'{"linksets":[{"linksetdbs":[{"dbto":"pmc",'
             b'"linkname":"pubmed_pmc","links":["100","200"]}]}]}')
    wrong = (b'<article><front><article-meta>'
             b'<article-id pub-id-type="pmid">99999999</article-id>'
             b'</article-meta></front><body><p>wrong</p></body></article>')
    correct = (b'<article><front><article-meta>'
               b'<article-id pub-id-type="pmid">40000001</article-id>'
               b'</article-meta></front><body><p>right</p></body></article>')

    def fetch(url):
        if "elink" in url:
            return links
        return wrong if "id=100" in url else correct

    xml, pmcid = fetch_pmc_xml("40000001", fetch=fetch)
    assert pmcid == "200" and xml == correct


def test_malformed_pmc_xml_is_retried_before_success():
    calls = {"xml": 0}

    def fetch(url):
        if "elink" in url:
            return ELINK_JSON
        calls["xml"] += 1
        return b"<bad" if calls["xml"] < 3 else JATS

    xml, pmcid = fetch_pmc_xml("40000001", fetch=fetch, sleep=lambda _: None)
    assert pmcid == "10500001" and xml == JATS and calls["xml"] == 3
