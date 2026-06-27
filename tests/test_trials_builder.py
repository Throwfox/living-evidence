from living_evidence.tools.sources.records import TrialRecord
from living_evidence.tools.sources.trials import trials_from_records
from living_evidence.tools.schema.models import Trial


def test_one_trial_per_nct():
    recs = [
        TrialRecord(nct="NCT1", title="T1", status="COMPLETED", start_year=2020,
                    result_pmids=["10"]),
        TrialRecord(nct="NCT2", title="T2", start_year=2021),
    ]
    trials = trials_from_records(recs)
    assert {t.nct for t in trials} == {"NCT1", "NCT2"}
    assert all(isinstance(t, Trial) for t in trials)
    t1 = next(t for t in trials if t.nct == "NCT1")
    assert t1.trial_id == "t_NCT1"
    assert t1.title == "T1"
    assert t1.result_pmids == ["10"]


def test_duplicate_nct_merges_result_pmids():
    recs = [
        TrialRecord(nct="NCT1", result_pmids=["10"]),
        TrialRecord(nct="NCT1", result_pmids=["20", "10"]),
    ]
    trials = trials_from_records(recs)
    assert len(trials) == 1
    assert trials[0].result_pmids == ["10", "20"]   # sorted, deduped


def test_empty_returns_empty():
    assert trials_from_records([]) == []
