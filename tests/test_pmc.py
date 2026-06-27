from living_evidence.tools.sources.pmc import (
    pmcid_for_pmid, jats_to_text, fetch_pmc_fulltext,
)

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


def test_fetch_pmc_xml_returns_raw_bytes():
    from living_evidence.tools.sources.pmc import fetch_pmc_xml
    def fetch(url):
        return ELINK_JSON if "elink" in url else JATS
    xml, pmcid = fetch_pmc_xml("40000001", fetch=fetch)
    assert pmcid == "10500001" and b"<body>" in xml
