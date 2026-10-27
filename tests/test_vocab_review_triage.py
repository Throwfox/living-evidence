from living_evidence.tools.normalize.vocab_review_triage import (
    structured_expression,
    triage_records,
)


def _proposal(pid, label, *, dimension="outcomes", frequency=1,
              status="review_pending", conflicts=None, composite=None):
    return {
        "proposal_id": pid,
        "status": status,
        "dimension": dimension,
        "source_labels": [label],
        "entry": {"label": label, "code": label.lower().replace(" ", "-"),
                  "composite": composite or [], "synonyms": [], "crosswalk": {}},
        "conflicts": conflicts or [],
        "occurrences": [{"claim_id": f"c{i}"} for i in range(frequency)],
        "occurrence_count": frequency,
    }


def _category(rows, pid):
    return next(row["category"] for row in rows if row["proposal_id"] == pid)


def test_safe_bioportal_exact_match_is_auto_resolved():
    rows = triage_records(
        [_proposal("p1", "Place of birth", dimension="confounders", frequency=34)],
        {"p1": {"review_tier": "bioportal_exact_quick_review"}},
    )
    assert _category(rows, "p1") == "auto_resolved"


def test_quarantine_takes_priority_over_quick_match():
    rows = triage_records(
        [_proposal("p1", "Place of birth", dimension="confounders",
                   status="quarantined", conflicts=[{"kind": "collision"}])],
        {"p1": {"review_tier": "bioportal_exact_quick_review"}},
    )
    assert _category(rows, "p1") == "pipeline_remediation"


def test_duplicate_follower_is_routed_to_auto_merge():
    rows = triage_records([
        _proposal("p1", "Country / geographic region", dimension="confounders", frequency=8),
        _proposal("p2", "Country—geographic region", dimension="confounders", frequency=2),
    ], {})
    assert _category(rows, "p2") == "auto_merge_duplicate"


def test_data_source_uses_registry_queue():
    rows = triage_records(
        [_proposal("p1", "PCORnet", dimension="data_sources", frequency=9)], {})
    assert _category(rows, "p1") == "data_source_registry"


def test_structured_population_and_outcome_are_reprocessed():
    proposals = [
        _proposal("p1", "Adults with obesity", dimension="populations", frequency=8),
        _proposal("p2", "Liver cirrhosis incidence", dimension="outcomes", frequency=1),
    ]
    rows = triage_records(proposals, {})
    assert _category(rows, "p1") == "structured_reprocess"
    assert _category(rows, "p2") == "structured_reprocess"
    assert structured_expression(proposals[0])[0]


def test_frequency_separates_expert_priority_and_provisional():
    rows = triage_records([
        _proposal("p1", "Cancer-related finding", frequency=5),
        _proposal("p2", "Rare cancer-related finding", frequency=4),
    ], {})
    assert _category(rows, "p1") == "expert_priority"
    assert _category(rows, "p2") == "provisional_run_local"


def test_partition_is_exhaustive_and_mutually_exclusive():
    proposals = [
        _proposal("a", "Country", dimension="confounders", frequency=10),
        _proposal("b", "PCORnet", dimension="data_sources", frequency=4),
        _proposal("c", "Adults with diabetes", dimension="populations", frequency=2),
        _proposal("d", "Rare finding", frequency=1),
    ]
    rows = triage_records(proposals, {
        "a": {"review_tier": "bioportal_canonical_quick_review"},
    })
    assert len(rows) == len(proposals)
    assert {row["proposal_id"] for row in rows} == {item["proposal_id"] for item in proposals}
    assert all(isinstance(row["category"], str) and row["category"] for row in rows)
