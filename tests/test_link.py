from living_evidence.tools.schema.models import Study, Trial, TrialRef, VenueType
from living_evidence.tools.pipeline.link import link_studies_trials


def _study(study_id, pmid=None, trials=None):
    return Study(study_id=study_id, venue_type=VenueType.peer_reviewed_journal,
                 identifiers=({"pmid": pmid} if pmid else {}), trials=trials or [])


def test_trial_result_pmid_links_to_study():
    studies = [_study("s_a", pmid="100")]
    trials = [Trial(trial_id="t_NCT1", nct="NCT1", result_pmids=["100"])]
    link_studies_trials(studies, trials)
    assert any(r.nct == "NCT1" and r.relation == "reports_results" for r in studies[0].trials)
    assert trials[0].studies == ["s_a"]


def test_declared_ref_upgraded_to_reports_results():
    studies = [_study("s_a", pmid="100", trials=[TrialRef(nct="NCT1", relation="declared_by_pub")])]
    trials = [Trial(trial_id="t_NCT1", nct="NCT1", result_pmids=["100"])]
    link_studies_trials(studies, trials)
    refs = [r for r in studies[0].trials if r.nct == "NCT1"]
    assert len(refs) == 1                         # no duplicate ref
    assert refs[0].relation == "reports_results"  # upgraded from declared_by_pub
    assert trials[0].studies == ["s_a"]


def test_declared_only_link_back_fills_trial_studies():
    studies = [_study("s_a", pmid="100", trials=[TrialRef(nct="NCT1", relation="declared_by_pub")])]
    trials = [Trial(trial_id="t_NCT1", nct="NCT1")]
    link_studies_trials(studies, trials)
    assert trials[0].studies == ["s_a"]


def test_result_pmid_with_no_matching_study_is_noop():
    studies = [_study("s_a", pmid="999")]
    trials = [Trial(trial_id="t_NCT1", nct="NCT1", result_pmids=["100"])]
    link_studies_trials(studies, trials)
    assert studies[0].trials == []
    assert trials[0].studies == []
