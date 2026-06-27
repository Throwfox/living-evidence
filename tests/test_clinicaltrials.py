from living_evidence.tools.sources.clinicaltrials import search_clinicaltrials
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
