import urllib.parse

from living_evidence.tools.sources.clinicaltrials import ctgov_term, search_clinicaltrials
from living_evidence.tools.sources.records import TrialRecord

CTGOV_JSON = b"""{
 "studies": [
  {"protocolSection": {
     "identificationModule": {"nctId": "NCT04000001", "briefTitle": "Semaglutide in cancer patients"},
     "statusModule": {"overallStatus": "COMPLETED", "startDateStruct": {"date": "2021-03"}},
     "referencesModule": {"references": [
        {"pmid": "40000099", "type": "RESULT"},
        {"pmid": "40000050", "type": "DERIVED"},
        {"pmid": "39999999", "type": "BACKGROUND"}
     ]}
  }}
 ]
}"""


def test_search_ctgov_returns_trialrecord_with_result_derived_pmids_only():
    def fake_fetch(url):
        return CTGOV_JSON

    trials = search_clinicaltrials("glp-1 cancer", page_size=1, fetch=fake_fetch)
    assert len(trials) == 1
    t = trials[0]
    assert isinstance(t, TrialRecord)
    assert t.nct == "NCT04000001"
    assert t.title == "Semaglutide in cancer patients"
    assert t.status == "COMPLETED"
    assert t.start_year == 2021
    # BACKGROUND ref dropped; only RESULT + DERIVED kept
    assert sorted(t.result_pmids) == ["40000050", "40000099"]


def test_search_ctgov_empty_returns_empty():
    def fake_fetch(url):
        return b'{"studies": []}'
    assert search_clinicaltrials("nothing", page_size=5, fetch=fake_fetch) == []


def test_search_ctgov_skips_record_without_nct():
    def fake_fetch(url):
        return b'{"studies": [{"protocolSection": {"identificationModule": {}}}]}'
    assert search_clinicaltrials("x", page_size=1, fetch=fake_fetch) == []


# The exact query a protocol-form draft put in the Find box (store glp1-cancer-webtest).
# ClinicalTrials.gov rejects any PubMed field tag: HTTP 400 "mismatched input '['".
FORM_QUERY = ('("adults with type 2 diabetes or obesity eligible for GLP-1 RA therapy"[tiab]) AND '
              '("GLP-1 receptor agonist use (any agent)"[tiab]) AND ("any cancer outcome"[tiab]) AND '
              '("target trial emulation"[tiab]) AND ("administrative claims"[tiab] OR '
              '"electronic health records (EHR)"[tiab]) AND ("2022"[dp] : "2026"[dp]) AND '
              'NOT (letter[pt] OR comment[pt] OR editorial[pt] OR preprint[pt])')


def test_ctgov_term_translates_form_query():
    assert ctgov_term(FORM_QUERY) == (
        '("adults with type 2 diabetes or obesity eligible for GLP-1 RA therapy") AND '
        '("GLP-1 receptor agonist use (any agent)") AND ("any cancer outcome") AND '
        '("target trial emulation") AND ("administrative claims" OR '
        '"electronic health records (EHR)")')


def test_ctgov_term_drops_filter_clauses_with_their_operator():
    assert ctgov_term('("2022"[dp] : "2026"[dp]) AND semaglutide[tiab]') == "semaglutide"
    assert ctgov_term('semaglutide[tiab] AND ("2022"[dp] : "2026"[dp]) AND cancer[tiab]') == "semaglutide AND cancer"
    assert ctgov_term('semaglutide NOT (letter[pt] OR editorial[pt])') == "semaglutide"
    assert ctgov_term('(semaglutide) AND medline[sb] NOT (letter[pt])') == "(semaglutide)"
    assert ctgov_term('semaglutide AND (randomized controlled trial[pt])') == "semaglutide"


def test_ctgov_term_strips_term_tags_but_keeps_ctgov_native_syntax():
    assert ctgov_term('"GLP-1"[Title/Abstract] OR liraglutide[MeSH Terms]') == '"GLP-1" OR liraglutide'
    assert ctgov_term('AREA[Condition]diabetes AND semaglutide') == 'AREA[Condition]diabetes AND semaglutide'
    assert ctgov_term('semaglutide AND cancer') == 'semaglutide AND cancer'


def test_search_ctgov_sends_translated_term():
    seen = []

    def fake_fetch(url):
        seen.append(urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["query.term"][0])
        return b'{"studies": []}'

    search_clinicaltrials('semaglutide[tiab] AND ("2022"[dp] : "2026"[dp])', page_size=5, fetch=fake_fetch)
    assert seen == ["semaglutide"]


def test_search_ctgov_skips_call_when_query_is_only_filters():
    # An empty query.term would return every trial on ClinicalTrials.gov.
    def fake_fetch(url):
        raise AssertionError("must not call CT.gov with an empty term")

    assert search_clinicaltrials('("2022"[dp] : "2026"[dp]) NOT (letter[pt])', page_size=5, fetch=fake_fetch) == []
