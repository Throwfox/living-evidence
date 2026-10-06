from living_evidence.tools.state.ledger import (
    new_state, set_protocol, record_run, record_extract, record_normalize, next_action, PHASES,
)
from tests.test_state_ledger import _protocol   # reuse the helper

NOW = "2026-06-18T00:00:00+00:00"


def test_normalize_in_phases_and_recorded():
    assert "normalize" in PHASES
    s = new_state("store", now=NOW)
    set_protocol(s, _protocol(), now=NOW)
    record_run(s, {"accepted": 2, "queued": 0, "rejected": 0, "total": 2, "trials": 0}, now=NOW)
    record_extract(s, {"studies_extracted": 2, "claims": 5, "flagged_claims": 0,
                       "needs_fulltext": [], "pmc_errors": []}, now=NOW)
    record_normalize(s, {"claims_coded": 5, "fields_coded": 18, "proposed_new": 2,
                         "unmapped": 1, "needs_review": 1,
                         "normalizer_unreachable": 3,
                         "bioportal_unreachable": 2}, now=NOW)
    assert s.phases["normalize"].counts["fields_coded"] == 18
    assert s.phases["normalize"].counts["normalizer_unreachable"] == 3
    assert s.phases["normalize"].counts["bioportal_unreachable"] == 2
    assert any(e.kind == "normalize" for e in s.lineage)
