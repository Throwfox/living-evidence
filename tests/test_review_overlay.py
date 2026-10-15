from living_evidence.tools.review.overlay import (
    Overlay, apply_to_study, apply_to_claim,
)
from living_evidence.tools.schema.models import (
    Study, Claim, ClaimRelevance, Facet, VenueType, Finding,
)


def _study():
    return Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                 identifiers={"pmid": "42175743"}, title="News item")


def _claim(ck="ck_abc", val=1.22):
    return Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                 intervention=Facet(label="Tirzepatide"), outcome=Facet(label="thyroid ca"),
                 population=Facet(label="adults"), comparator=Facet(label="placebo"),
                 finding=Finding(effect="OR", value=val, ci=[0.22, 6.8]),
                 relevance=ClaimRelevance(disposition="protocol_specific", reason="in scope"),
                 content_key=ck)


def test_overlay_from_dict_and_lookup():
    ov = Overlay.from_dict({
        "studies": {"pmid:42175743": {"verdict": "reject", "note": "news"}},
        "claims": {"ck_abc": {"verdict": "flag", "note": "check"}},
    })
    assert ov.study("pmid:42175743")["verdict"] == "reject"
    assert ov.claim("ck_abc")["verdict"] == "flag"
    assert ov.study("pmid:nope") is None


def test_apply_study_reject_excludes():
    ov = Overlay.from_dict({"studies": {"pmid:42175743": {"verdict": "reject", "note": "news"}}})
    s, decision = apply_to_study(_study(), ov)
    assert decision == "reject"
    assert s.needs_review is True and "reject" in " ".join(s.review_reasons).lower()


def test_apply_claim_field_correction_overrides_value():
    ov = Overlay.from_dict({"claims": {"ck_abc": {
        "verdict": "approve",
        "field_corrections": {"finding.value": {"value": 2.5, "ci": [0.49, 12.86],
                                                 "note": "per Table 3"}}}}})
    c, decision = apply_to_claim(_claim(), ov)
    assert c.finding.value == 2.5 and c.finding.ci == [0.49, 12.86]
    assert c.needs_review is False
    assert any("human-corrected" in r for r in c.review_reasons)


def test_apply_claim_note_only_correction_not_logged_as_corrected():
    ov = Overlay.from_dict({"claims": {"ck_abc": {
        "verdict": "approve",
        "field_corrections": {"finding.value": {"note": "looks plausible, no change"}}}}})
    c, _ = apply_to_claim(_claim(), ov)
    assert c.finding.value == 1.22  # unchanged
    assert not any("human-corrected" in r for r in c.review_reasons)
    assert any("human note" in r for r in c.review_reasons)


def test_apply_claim_flag_sets_needs_review():
    ov = Overlay.from_dict({"claims": {"ck_abc": {"verdict": "flag", "note": "verify vs Table 3"}}})
    c, _ = apply_to_claim(_claim(), ov)
    assert c.needs_review is True and "verify vs Table 3" in " ".join(c.review_reasons)


def test_no_overlay_entry_is_noop():
    ov = Overlay.from_dict({})
    s, sd = apply_to_study(_study(), ov)
    c, cd = apply_to_claim(_claim(), ov)
    assert sd is None and cd is None and c.finding.value == 1.22


def test_stale_keys_detected():
    ov = Overlay.from_dict({"claims": {"ck_gone": {"verdict": "approve"},
                                       "ck_abc": {"verdict": "flag"}}})
    assert ov.stale_claim_keys({"ck_abc"}) == {"ck_gone"}


def test_rollup_counts():
    ov = Overlay.from_dict({"claims": {
        "ck_a": {"verdict": "approve"},
        "ck_b": {"verdict": "reject"},
        "ck_c": {"verdict": "flag"},
        "ck_d": {"verdict": "approve", "field_corrections": {"finding.value": {"value": 1}}},
    }})
    r = ov.rollup(present_claim_keys={"ck_a", "ck_b", "ck_c", "ck_d"})
    assert r == {"approved": 2, "rejected": 1, "flagged": 1, "corrected": 1, "stale": 0}


def test_apply_claim_reject_leaves_visible_marker():
    ov = Overlay.from_dict({"claims": {"ck_abc": {"verdict": "reject", "note": "no intervention"}}})
    c, decision = apply_to_claim(_claim(), ov)
    assert decision == "reject"
    assert any("rejected" in r.lower() for r in c.review_reasons)
    assert "no intervention" in " ".join(c.review_reasons)
    assert c.needs_review is False   # decided, not pending


def test_apply_text_relabel_overwrites_and_nulls_code():
    from living_evidence.tools.review.overlay import Overlay, apply_to_claim
    from living_evidence.tools.schema.models import Claim, Facet
    claim = Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                  intervention=Facet(label="GLP-1 RA"),
                  outcome=Facet(label="enrichment", code="C_enr"),
                  population=Facet(label="T2D"), content_key="ck_1")
    ov = Overlay.from_dict({"claims": {"ck_1": {
        "verdict": "approve",
        "field_corrections": {"outcome.label": {
            "text": "decreased", "was": "enrichment", "note": "per Fig 2B"}}}}})
    updated, verdict = apply_to_claim(claim, ov)
    assert updated.outcome.label == "decreased"
    assert updated.outcome.code is None           # stale code nulled on read
    assert verdict == "approve"
    assert any("'enrichment' → 'decreased'" in r and "per Fig 2B" in r
               for r in updated.review_reasons)


def test_apply_text_relabel_on_non_label_keeps_code():
    from living_evidence.tools.review.overlay import Overlay, apply_to_claim
    from living_evidence.tools.schema.models import Claim, Facet, Finding
    claim = Claim(claim_id="c_2", study_id="s_1", frame="PICO",
                  intervention=Facet(label="GLP-1 RA"),
                  outcome=Facet(label="MACE", code="C_mace"),
                  population=Facet(label="T2D"),
                  finding=Finding(effect="OR", direction="increased"),
                  content_key="ck_2")
    ov = Overlay.from_dict({"claims": {"ck_2": {
        "field_corrections": {"finding.direction": {"text": "decreased", "was": "increased"}}}}})
    updated, _ = apply_to_claim(claim, ov)
    assert updated.finding.direction == "decreased"
    assert updated.outcome.code == "C_mace"       # untouched: not a .label relabel


def test_apply_numeric_correction_unchanged():
    from living_evidence.tools.review.overlay import Overlay, apply_to_claim
    from living_evidence.tools.schema.models import Claim, Facet, Finding
    claim = Claim(claim_id="c_3", study_id="s_1", frame="PICO",
                  intervention=Facet(label="GLP-1 RA"),
                  outcome=Facet(label="MACE"), population=Facet(label="T2D"),
                  finding=Finding(effect="OR", value=1.0), content_key="ck_3")
    ov = Overlay.from_dict({"claims": {"ck_3": {
        "field_corrections": {"finding.value": {
            "value": 2.5, "ci": [0.49, 12.86], "text": "2.50 ci 0.49-12.86",
            "note": "Table 3"}}}}})
    updated, _ = apply_to_claim(claim, ov)
    assert updated.finding.value == 2.5           # numeric branch wins; text ignored
    assert updated.finding.ci == [0.49, 12.86]
    assert any(r.startswith("human-corrected finding.value") for r in updated.review_reasons)


def test_apply_note_only_unknown_path():
    from living_evidence.tools.review.overlay import Overlay, apply_to_claim
    from living_evidence.tools.schema.models import Claim, Facet
    claim = Claim(claim_id="c_4", study_id="s_1", frame="PICO",
                  intervention=Facet(label="GLP-1 RA"),
                  outcome=Facet(label="MACE"), population=Facet(label="T2D"),
                  content_key="ck_4")
    ov = Overlay.from_dict({"claims": {"ck_4": {
        "field_corrections": {"outcome.lable": {"text": "typo path", "note": "n"}}}}})
    updated, _ = apply_to_claim(claim, ov)
    assert updated.outcome.label == "MACE"        # typo path -> not applied
    assert any("human note on outcome.lable" in r for r in updated.review_reasons)
