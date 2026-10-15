from living_evidence.tools.claims.hierarchy import attach_hierarchy
from living_evidence.tools.review.overlay import Overlay, apply_to_claim
from living_evidence.tools.schema.models import Claim, ClaimRelevance, Facet, Finding


def _claim():
    return attach_hierarchy(Claim(
        claim_id="c_1", study_id="s_1", frame="PICO",
        population=Facet(label="Adults"), intervention=Facet(label="Drug"),
        comparator=Facet(label="Placebo"), outcome=Facet(label="Cancer"),
        finding=Finding(effect="HR", value=0.8, quote="HR 0.8"),
        relevance=ClaimRelevance(disposition="protocol_specific", reason="scope"),
        content_key="legacy-key",
    ))


def test_family_approval_never_blanket_approves_estimate():
    claim = _claim()
    overlay = Overlay({}, {}, {claim.review_keys["family"]: {"verdict": "approve"}}, {})
    assert overlay.family_decision(claim)["verdict"] == "approve"
    assert overlay.claim_decision(claim) is None
    projected, verdict = apply_to_claim(claim, overlay)
    assert verdict is None and projected == claim


def test_estimate_review_is_most_specific_and_legacy_fallback_survives():
    claim = _claim()
    estimate = Overlay({}, {claim.review_keys["estimate"]: {"verdict": "reject"}})
    assert estimate.claim_decision(claim)["verdict"] == "reject"
    legacy = Overlay({}, {claim.content_key: {"verdict": "flag"}})
    assert legacy.claim_decision(claim)["verdict"] == "flag"
