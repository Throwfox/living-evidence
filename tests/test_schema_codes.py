from living_evidence.tools.schema.models import Claim, Facet


def test_claim_codes_fields():
    c = Claim(claim_id="c_x", study_id="s_x", frame="PICO",
              intervention=Facet(label="GLP-1 RA", code="glp1-ra"),
              outcome=Facet(label="MACE", code="MACE"),
              population=Facet(label="T2D"),
              codes={"rwe.data_source_name": "optum"},
              code_status="provisional",
              outcome_components=["cv-death", "nonfatal-mi"])
    assert c.intervention.code == "glp1-ra"
    assert c.codes["rwe.data_source_name"] == "optum"
    assert c.code_status == "provisional"
    assert c.outcome_components == ["cv-death", "nonfatal-mi"]


def test_claim_codes_default_empty():
    c = Claim(claim_id="c_x", study_id="s_x", frame="PICO",
              intervention=Facet(label="i"), outcome=Facet(label="o"),
              population=Facet(label="p"))
    assert c.codes == {}
    assert c.code_status is None
    assert c.outcome_components == []
    assert c.outcome.code is None
