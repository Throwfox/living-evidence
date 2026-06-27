from living_evidence.tools.schema.models import (
    Study, HeadlineClaim, HeadlineFidelity, VenueType)


def test_headline_models_defaults_and_roundtrip():
    hc = HeadlineClaim(text="GLP-1 RAs reduce cancer risk", verdict="overclaim",
                       mapped_claim_ids=["c_1"], rationale="abstract drops the null CI")
    hf = HeadlineFidelity(verdict="overclaim", headline_claims=[hc], fetched="full-text")
    assert hf.source == "title+abstract"
    s = Study(study_id="s_x", venue_type=VenueType.peer_reviewed_journal, headline_fidelity=hf)
    dumped = s.model_dump(mode="json")
    again = Study.model_validate(dumped)
    assert again.headline_fidelity.verdict == "overclaim"
    assert again.headline_fidelity.headline_claims[0].mapped_claim_ids == ["c_1"]


def test_study_backcompat_without_fidelity_field():
    # an old node dict with no headline_fidelity key still loads
    s = Study(study_id="s_y", venue_type=VenueType.peer_reviewed_journal)
    assert s.headline_fidelity is None
    raw = s.model_dump(mode="json")
    raw.pop("headline_fidelity", None)
    assert Study.model_validate(raw).headline_fidelity is None
