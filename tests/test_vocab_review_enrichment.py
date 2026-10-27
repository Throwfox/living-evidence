from living_evidence.tools.normalize.vocab_review_enrichment import (
    _canonical_concept_matches,
    _conservative_canonical,
    _historical_evidence,
    _history_index,
    _tier,
)
from living_evidence.tools.normalize.vocab_review_enrichment import enrich


def _proposal(**overrides):
    value = {
        "proposal_id": "p1",
        "status": "review_pending",
        "dimension": "outcomes",
        "source_labels": ["Colorectal cancer"],
        "entry": {"label": "Colorectal cancer", "composite": []},
    }
    value.update(overrides)
    return value


def test_history_is_joined_by_dimension_and_normalized_label():
    history = [{
        "dimension": "outcomes",
        "label": "  Colorectal   Cancer ",
        "final_disposition": "found_no_overlap",
        "verified_ids": {"SNOMEDCT": "363406005"},
    }]
    out = _historical_evidence(_proposal(), _history_index(history))
    assert out["matched_history_records"] == 1
    assert out["historical_dispositions"] == ["found_no_overlap"]
    assert out["historical_verified_ids"] == {"SNOMEDCT": ["363406005"]}


def test_history_join_treats_dash_variants_as_formatting_equivalent():
    history = [{
        "dimension": "data_sources",
        "label": "PCORnet–UTSW",
        "final_disposition": "valid_no_match",
        "verified_ids": {},
    }]
    proposal = _proposal(
        dimension="data_sources",
        source_labels=["PCORnet-UTSW"],
        entry={"label": "PCORnet-UTSW", "composite": []},
    )
    out = _historical_evidence(proposal, _history_index(history))
    assert out["matched_history_records"] == 1
    assert out["historical_dispositions"] == ["valid_no_match"]


def test_current_single_exact_match_enters_quick_review():
    exact = {"concepts": [{"pref_label": "Colorectal cancer", "obsolete": False}]}
    tier, _ = _tier(_proposal(), {"historical_verified_ids": {}}, exact)
    assert tier == "bioportal_exact_quick_review"


def test_multiple_exact_labels_with_one_canonical_source_match_are_resolved():
    exact = {"concepts": [
        {"pref_label": "Colorectal cancer", "obsolete": False},
        {"pref_label": "Malignant neoplasm of colon and rectum", "obsolete": False},
    ]}
    tier, _ = _tier(_proposal(), {"historical_verified_ids": {}}, exact)
    assert tier == "bioportal_canonical_quick_review"


def test_historical_related_ids_are_retained_when_exact_search_misses():
    history = {"historical_verified_ids": {"SNOMEDCT": ["363406005"]},
               "historical_dispositions": ["found_no_overlap"]}
    tier, _ = _tier(_proposal(), history, {"concepts": []})
    assert tier == "bioportal_related_expert_review"


def test_conservative_canonicalization_only_removes_formatting_differences():
    assert _conservative_canonical("PCORnet–UTSW") == _conservative_canonical(
        "PCORnet - UTSW")
    assert _conservative_canonical("prior_antithrombotic_use") == (
        _conservative_canonical("prior antithrombotic use"))
    assert _conservative_canonical("BMI ≥30 kg/m²") == (
        _conservative_canonical("BMI ≥30 kg / m2"))
    assert _conservative_canonical("BMI ≥30") != _conservative_canonical("BMI >30")
    assert _conservative_canonical("non-melanoma") != _conservative_canonical("melanoma")


def test_historical_concept_synonym_can_enter_canonical_quick_review():
    proposal = _proposal(source_labels=["PCORnet–UTSW"],
                         entry={"label": "PCORnet–UTSW", "composite": []})
    concepts = [{
        "ontology": "TEST",
        "code": "1",
        "pref_label": "PCORnet UTSW",
        "synonyms": ["PCORnet-UTSW"],
        "cui": ["C1"],
        "obsolete": False,
    }]
    assert len(_canonical_concept_matches(proposal, concepts)) == 1
    tier, _ = _tier(proposal, {"historical_verified_ids": {"TEST": ["1"]}},
                    {"concepts": []}, concepts)
    assert tier == "bioportal_canonical_quick_review"


def test_canonical_match_keeps_ambiguous_concepts_in_expert_review():
    proposal = _proposal(source_labels=["Radiotherapy"],
                         entry={"label": "Radiotherapy", "composite": []})
    concepts = [
        {"ontology": "A", "code": "1", "pref_label": "Radiotherapy",
         "synonyms": [], "cui": ["C1"], "obsolete": False},
        {"ontology": "B", "code": "2", "pref_label": "Radiation therapy",
         "synonyms": ["Radiotherapy"], "cui": ["C2"], "obsolete": False},
    ]
    tier, _ = _tier(proposal, {"historical_verified_ids": {"A": ["1"]}},
                    {"concepts": []}, concepts)
    assert tier == "bioportal_related_expert_review"


def test_enrichment_does_not_query_quarantined_proposal(tmp_path, monkeypatch):
    pool = tmp_path / "pool.json"
    audit = tmp_path / "audit.json"
    output = tmp_path / "output.json"
    pool.write_text(__import__("json").dumps({"records": {"p1": _proposal(
        status="quarantined")}}), encoding="utf-8")
    audit.write_text(__import__("json").dumps([{
        "dimension": "outcomes", "label": "Colorectal cancer",
        "final_disposition": "found_no_overlap", "verified_ids": {},
    }]), encoding="utf-8")

    def fail_search(*args, **kwargs):
        raise AssertionError("quarantined proposals must not trigger BioPortal")

    monkeypatch.setattr(
        "living_evidence.agent.bioportal.BioPortalCrosswalkClient.search", fail_search)
    result = enrich(proposal_pool=pool, lookup_audit=audit, output=output,
                    api_key="configured", workers=1)
    assert result["new_exact_queries"] == 0
    assert result["records"]["p1"]["exact_query_cache_key"] is None
