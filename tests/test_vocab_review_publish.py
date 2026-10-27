import json

from living_evidence.tools.normalize.governance import vocabulary_identity
from living_evidence.tools.normalize.vocab_review_publish import (
    build_grounded_publication_package,
)


def _vocab_root(tmp_path):
    root = tmp_path / "vocab"
    root.mkdir()
    for dimension in (
            "populations", "interventions", "comparators", "outcomes",
            "data_sources", "confounders"):
        (root / f"{dimension}.json").write_text("[]", encoding="utf-8")
    return root


def _write(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def _proposal(proposal_id, code, label, *, dimension="outcomes"):
    return {
        "proposal_id": proposal_id, "dimension": dimension,
        "entry": {"code": code, "label": label, "synonyms": [], "crosswalk": {}},
        "occurrence_count": 1, "source_labels": [label], "decision_identity": {},
    }


def _triage_row(proposal_id, code, label, matches, *, dimension="outcomes",
                frequency=1, tier="bioportal_exact_quick_review"):
    return {
        "proposal_id": proposal_id, "proposed_term": label,
        "proposed_code": code, "dimension": dimension, "frequency": frequency,
        "category": "auto_resolved", "conflict_count": 0,
        "composite_parts": [], "source_labels": [label],
        "bioportal_review_tier": tier,
        "bioportal": {"canonical_matches": matches},
    }


def test_builds_version_bound_package_and_defers_ambiguous_external_id(tmp_path):
    root = _vocab_root(tmp_path)
    base = vocabulary_identity(root)
    proposals = [
        _proposal("p_safe", "safe", "Safe outcome"),
        _proposal("p_ambiguous", "ambiguous", "Ambiguous outcome"),
    ]
    delta = _write(tmp_path / "delta.json", {
        "delta_id": "vd_source", "base_vocabulary": base, "proposals": proposals,
    })
    triage = _write(tmp_path / "triage.json", {"records": [
        _triage_row("p_safe", "safe", "Safe outcome", [
            {"ontology": "SNOMEDCT", "code": "1", "obsolete": False}]),
        _triage_row("p_ambiguous", "ambiguous", "Ambiguous outcome", [
            {"ontology": "SNOMEDCT", "code": "2", "obsolete": False},
            {"ontology": "SNOMEDCT", "code": "3", "obsolete": False}]),
    ]})

    package = build_grounded_publication_package(triage, delta, vocab_root=root)

    assert package["audit"]["published"] == 1
    assert package["audit"]["deferred"] == 1
    assert package["decisions"]["p_safe"]["entry"]["crosswalk"] == {"SNOMEDCT": "1"}
    assert package["delta"]["base_vocabulary"]["fingerprint"] == base["fingerprint"]


def test_merges_same_grounded_concept_and_drops_shared_alias(tmp_path):
    root = _vocab_root(tmp_path)
    base = vocabulary_identity(root)
    proposals = [
        _proposal("p_leader", "cirrhosis", "Cirrhosis", dimension="confounders"),
        _proposal("p_merge", "hepatic-cirrhosis", "Hepatic cirrhosis",
                  dimension="confounders"),
        _proposal("p_other", "fibrosis", "Fibrosis", dimension="confounders"),
    ]
    delta = _write(tmp_path / "delta.json", {
        "delta_id": "vd_source", "base_vocabulary": base, "proposals": proposals,
    })
    match = [{"ontology": "SNOMEDCT", "code": "19943007", "obsolete": False}]
    leader = _triage_row("p_leader", "cirrhosis", "Cirrhosis", match,
                         dimension="confounders", frequency=5)
    leader["source_labels"] = ["Cirrhosis", "liver scarring"]
    merged = _triage_row("p_merge", "hepatic-cirrhosis", "Hepatic cirrhosis", match,
                         dimension="confounders", frequency=1)
    other = _triage_row("p_other", "fibrosis", "Fibrosis", [
        {"ontology": "SNOMEDCT", "code": "999", "obsolete": False}],
        dimension="confounders", frequency=2)
    other["source_labels"] = ["Fibrosis", "liver scarring"]
    triage = _write(tmp_path / "triage.json", {"records": [leader, merged, other]})

    package = build_grounded_publication_package(triage, delta, vocab_root=root)

    assert package["audit"]["published"] == 2
    assert package["audit"]["merged_proposal_ids"] == ["p_merge"]
    published = {row["proposal_id"]: row for row in package["audit"]["published_records"]}
    assert "Hepatic cirrhosis" in published["p_leader"]["published_aliases"]
    assert "liver scarring" in published["p_leader"]["dropped_ambiguous_aliases"]


def test_local_exact_reuse_is_receipted_without_a_delta_record(tmp_path):
    root = _vocab_root(tmp_path)
    delta = _write(tmp_path / "delta.json", {
        "delta_id": "vd_source", "base_vocabulary": vocabulary_identity(root),
        "proposals": [],
    })
    row = _triage_row(
        "p_reused", "existing", "Existing", [], tier="local_exact_reuse")
    triage = _write(tmp_path / "triage.json", {"records": [row]})

    package = build_grounded_publication_package(triage, delta, vocab_root=root)

    assert package["audit"]["published"] == 0
    assert package["audit"]["reused_or_merged"] == 1
    assert package["audit"]["deferred"] == 0
