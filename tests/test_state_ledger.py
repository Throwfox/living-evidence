from living_evidence.tools.state.ledger import (
    ProjectState, Protocol, Picos, PhaseState, PhaseStatus, Decision, LineageEvent,
    new_state, set_protocol, add_decision, record_run, next_action, PHASES,
)

NOW = "2026-06-14T00:00:00+00:00"
NOW2 = "2026-06-15T00:00:00+00:00"


def _protocol(scope="GLP-1 and cancer (union)"):
    return Protocol(
        research_question="Does GLP-1 RA affect cancer outcomes?",
        picos=Picos(population="cancer patients or general", intervention="GLP-1 RA",
                    comparator="any", outcome="any", study_design="any human"),
        inclusion=["human studies of GLP-1 RA related to cancer"],
        exclusion=["non-GLP-1 interventions"],
        scope_string=scope,
    )


def test_new_state_has_all_phases_extract_blocked():
    s = new_state("store", now=NOW, query="glp-1 cancer")
    assert set(s.phases) == set(PHASES)
    assert s.phases["find"].status == PhaseStatus.pending
    assert s.phases["extract"].status == PhaseStatus.blocked
    assert s.created == NOW and s.updated == NOW
    assert s.query == "glp-1 cancer"
    assert s.protocol is None


def test_set_protocol_first_time_version_1():
    s = new_state("store", now=NOW)
    p = set_protocol(s, _protocol(), now=NOW)
    assert p.version == 1
    assert s.protocol.scope_string == "GLP-1 and cancer (union)"
    assert s.protocol.history == []
    assert any(e.kind == "intent-bump" for e in s.lineage)
    assert s.updated == NOW


def test_set_protocol_again_bumps_version_and_keeps_history():
    s = new_state("store", now=NOW)
    set_protocol(s, _protocol("scope v1"), now=NOW)
    set_protocol(s, _protocol("scope v2"), now=NOW2)
    assert s.protocol.version == 2
    assert s.protocol.scope_string == "scope v2"
    assert len(s.protocol.history) == 1
    assert s.protocol.history[0].version == 1
    assert s.protocol.history[0].scope_string == "scope v1"


def test_add_decision_appends_dated_entry():
    s = new_state("store", now=NOW)
    add_decision(s, note="relaxed population to union", actor="user", now=NOW2)
    assert len(s.decisions) == 1
    d = s.decisions[0]
    assert d.note == "relaxed population to union" and d.actor == "user" and d.date == NOW2
    assert s.updated == NOW2


def test_record_run_maps_counts_to_phases():
    s = new_state("store", now=NOW)
    result = {"accepted": 2, "queued": 1, "rejected": 4, "flagged": 1, "total": 7, "trials": 6}
    record_run(s, result, now=NOW2)
    assert s.phases["find"].status == PhaseStatus.done
    assert s.phases["find"].counts == {"studies": 7, "trials": 6}
    assert s.phases["find"].last_run == NOW2
    assert s.phases["digest"].status == PhaseStatus.done
    assert s.phases["judge"].counts == {"screened": 7, "rejected": 4}
    assert s.phases["gate"].counts == {"accepted": 2, "queued": 1, "flagged": 1}
    assert s.phases["extract"].status == PhaseStatus.blocked
    assert any(e.kind == "run" for e in s.lineage)


def test_next_action_progression():
    s = new_state("store", now=NOW)
    assert "intent" in next_action(s).lower()
    set_protocol(s, _protocol(), now=NOW)
    assert "find" in next_action(s).lower()
    record_run(s, {"accepted": 1, "queued": 0, "rejected": 0, "total": 1, "trials": 0}, now=NOW2)
    nxt = next_action(s).lower()
    assert "review" in nxt or "extract" in nxt


def test_record_extract_unblocks_phase():
    from living_evidence.tools.state.ledger import record_extract, next_action
    s = new_state("store", now=NOW)
    set_protocol(s, _protocol(), now=NOW)
    # simulate post-find state so next_action focuses on extract
    record_run(s, {"accepted": 3, "queued": 0, "rejected": 1, "total": 4, "trials": 0}, now=NOW2)
    assert s.phases["extract"].status == PhaseStatus.blocked
    res = {"studies_extracted": 2, "claims": 5, "flagged_claims": 1, "verify_mismatches": 1,
           "verifier_technical_failures": 2, "claim_id_collision_claims": 3,
           "needs_fulltext": [{"pmid": "1"}, {"pmid": "2"}], "pmc_errors": [{"pmid": "3"}]}
    record_extract(s, res, now=NOW2)
    assert s.phases["extract"].status == PhaseStatus.done
    assert s.phases["extract"].counts == {"studies_extracted": 2, "skipped": 0, "claims": 5,
                                           "flagged_claims": 1, "verify_mismatches": 1,
                                               "verifier_technical_failures": 2,
                                               "verification_attempted": 0,
                                               "verification_evaluable": 0,
                                               "claim_id_collision_claims": 3,
                                               "store_integrity_errors": 0,
                                               "needs_fulltext": 2, "pmc_errors": 1,
                                               "fulltext_errors": 0,
                                               "source_identity_quarantined_claims": 0,
                                               "fulltext_verified": 0,
                                               "fulltext_identity_mismatch": 0,
                                               "fulltext_identity_ambiguous": 0,
                                               "fulltext_license_ambiguous": 0,
                                               "fulltext_tdm_only": 0,
                                               "fulltext_access_denied": 0,
                                               "fulltext_oa_landing_only": 0,
                                               "fulltext_closed_access": 0,
                                               "fulltext_invalid": 0}
    assert any(e.kind == "extract" for e in s.lineage)
    assert "claims" in next_action(s).lower()


def test_record_extract_stays_blocked_on_fulltext_technical_error():
    from living_evidence.tools.state.ledger import record_extract
    s = new_state("store", now=NOW)
    record_extract(s, {
        "studies_extracted": 0, "claims": 0, "needs_fulltext": [],
        "pmc_errors": [{"study_id": "s_1"}],
        "fulltext_errors": [{"study_id": "s_1", "disposition": "transient_error"}],
    }, now=NOW2)
    assert s.phases["extract"].status == PhaseStatus.blocked
    assert s.phases["extract"].counts["fulltext_errors"] == 1


def test_record_review_sets_phase_and_next_action():
    from living_evidence.tools.state.ledger import record_review, record_extract, next_action
    s = new_state("store", now=NOW)
    set_protocol(s, _protocol(), now=NOW)
    record_run(s, {"accepted": 3, "queued": 0, "rejected": 0, "total": 3, "trials": 0}, now=NOW2)
    record_extract(s, {"studies_extracted": 3, "claims": 9, "flagged_claims": 0,
                       "needs_fulltext": [], "pmc_errors": []}, now=NOW2)
    # after extract, before review -> next_action points to review
    assert "review" in next_action(s).lower()
    record_review(s, {"approved": 5, "rejected": 1, "flagged": 2, "corrected": 1, "stale": 0}, now=NOW2)
    assert s.phases["review"].status == PhaseStatus.done
    assert s.phases["review"].counts == {"approved": 5, "rejected": 1, "flagged": 2,
                                         "corrected": 1, "stale": 0}
    assert any(e.kind == "review" for e in s.lineage)
