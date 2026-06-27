from living_evidence.tools.schema.models import Study, Synthesis, VenueType


def test_synthesis_holds_review_level_metadata():
    syn = Synthesis(n_studies=12, n_participants=340000,
                    databases=["MEDLINE", "Embase"], search_dates="inception-2024",
                    model="random_effects", k_estimates=12,
                    heterogeneity_i2=43.0, heterogeneity_tau2=0.02,
                    heterogeneity_q_p=0.07, pub_bias_assessed=True,
                    registration_id="CRD42024000001")
    assert syn.n_studies == 12
    assert syn.databases == ["MEDLINE", "Embase"]
    assert syn.heterogeneity_i2 == 43.0
    assert syn.registration_id == "CRD42024000001"


def test_study_synthesis_optional_defaults_none():
    s = Study(study_id="s_x", venue_type=VenueType.peer_reviewed_journal)
    assert s.synthesis is None
    s2 = Study(study_id="s_y", venue_type=VenueType.peer_reviewed_journal,
               synthesis=Synthesis(n_studies=5))
    assert s2.synthesis.n_studies == 5
