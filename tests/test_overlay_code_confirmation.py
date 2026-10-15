from living_evidence.tools.review.overlay import Overlay, apply_to_claim
from living_evidence.tools.schema.models import Claim, ClaimRelevance, Facet


def _claim():
    return Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                 intervention=Facet(label="GLP-1 RA"), outcome=Facet(label="MACE-ish"),
                 population=Facet(label="T2D"), content_key="ck_1",
                 relevance=ClaimRelevance(disposition="protocol_specific", reason="in scope"))


def test_code_correction_sets_facet_code():
    ov = Overlay.from_dict({"claims": {"ck_1": {
        "field_corrections": {"outcome.code": {"value": "MACE", "note": "confirmed per Table"}}}}})
    out, _ = apply_to_claim(_claim(), ov)
    assert out.outcome.code == "MACE"
    assert any("outcome.code" in r for r in out.review_reasons)


def test_code_correction_with_approve_verdict():
    ov = Overlay.from_dict({"claims": {"ck_1": {
        "verdict": "approve",
        "field_corrections": {"intervention.code": {"value": "glp1-ra"}}}}})
    out, verdict = apply_to_claim(_claim(), ov)
    assert out.intervention.code == "glp1-ra"
    assert verdict == "approve"
    assert out.needs_review is False
