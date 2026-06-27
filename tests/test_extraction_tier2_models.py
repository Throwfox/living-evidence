from living_evidence.tools.schema.models import (
    Arm, RCTMethods, Transparency, Claim, Study, Facet, VenueType)


def test_rct_and_transparency_roundtrip():
    rct = RCTMethods(registration_id="NCT01", randomization_method="computer",
                     allocation_concealment="central", blinding=["participants", "assessors"],
                     arms=[Arm(label="tirzepatide", n_randomized=100, n_analyzed=95)],
                     analysis_set="ITT", harms=["nausea"])
    c = Claim(claim_id="c_1", study_id="s_1", frame="PICO",
              intervention=Facet(label="tirzepatide"),
              outcome=Facet(label="hba1c", is_primary=True),
              population=Facet(label="t2d"), rct=rct)
    again = Claim.model_validate(c.model_dump(mode="json"))
    assert again.rct.arms[0].n_randomized == 100
    assert again.outcome.is_primary is True
    t = Transparency(funding="NIH", conflicts="none", data_sharing="on request")
    s = Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal, transparency=t)
    assert Study.model_validate(s.model_dump(mode="json")).transparency.funding == "NIH"


def test_tier2_backcompat_absent_fields():
    c = Claim(claim_id="c_1", study_id="s_1", frame="PICO",
              intervention=Facet(label="x"), outcome=Facet(label="y"), population=Facet(label="z"))
    assert c.rct is None and c.outcome.is_primary is None
    s = Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal)
    assert s.transparency is None
