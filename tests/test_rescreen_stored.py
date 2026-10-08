"""Re-screen the STORED corpus against the active design-focus exclusion.

FIND screens new papers at intake, but a study already in `studies/` whose class
is changed afterwards (manual reclassification, focus change) is never re-judged
by FIND — its watermark has passed. `rescreen_store` ejects any stored study now
in the excluded set and cascade-deletes its claims, so the reclassification
propagates instead of stranding off-policy studies + claims in the synthesis.
"""
from living_evidence.tools.schema.models import (
    Study, Claim, Facet, VenueType, Relevance)
from living_evidence.tools.schema.mdio import write_node, read_node
from living_evidence.tools.pipeline.rescreen import rescreen_store


def _study(sid, study_class=None, study_design=None, claims=None):
    return Study(study_id=sid, title=f"T-{sid}",
                 venue_type=VenueType.peer_reviewed_journal,
                 study_class=study_class, study_design=study_design,
                 claims=claims or [],
                 relevance=Relevance(relevant=True))


def _claim(cid, sid):
    return Claim(claim_id=cid, study_id=sid, frame="PICO",
                 intervention=Facet(label="GLP-1 RA"), outcome=Facet(label="out"),
                 population=Facet(label="pop"), content_key=f"ck_{cid}")


def _seed(tmp_path):
    (tmp_path / "studies").mkdir()
    (tmp_path / "claims").mkdir()
    # kept: observational (not in excluded set) with one claim
    write_node(_study("s_keep", study_class="observational", claims=["c_keep"]),
               tmp_path / "studies" / "s_keep.json")
    write_node(_claim("c_keep", "s_keep"), tmp_path / "claims" / "c_keep.json")
    # ejected: preclinical_human with two claims
    write_node(_study("s_pre", study_class="preclinical_human",
                      claims=["c_pre1", "c_pre2"]),
               tmp_path / "studies" / "s_pre.json")
    write_node(_claim("c_pre1", "s_pre"), tmp_path / "claims" / "c_pre1.json")
    write_node(_claim("c_pre2", "s_pre"), tmp_path / "claims" / "c_pre2.json")


def test_rescreen_ejects_excluded_class_and_cascades_claims(tmp_path):
    _seed(tmp_path)
    out = rescreen_store(tmp_path, {"preclinical_human"}, scope_label="scope")

    assert out["rescreened"] == 1
    assert out["claims_purged"] == 2
    assert out["ejected"] == ["s_pre"]

    # preclinical study moved studies/ -> _rejected/, with the same reason FIND uses
    assert not (tmp_path / "studies" / "s_pre.json").exists()
    rej = read_node(tmp_path / "_rejected" / "s_pre.json")
    assert rej.relevance.relevant is False
    assert rej.relevance.reason == "excluded by study class: preclinical_human"
    assert rej.claims == []          # claim links cleared on the ejected study

    # its claim files are gone
    assert not (tmp_path / "claims" / "c_pre1.json").exists()
    assert not (tmp_path / "claims" / "c_pre2.json").exists()

    # the observational study + its claim are untouched
    assert (tmp_path / "studies" / "s_keep.json").exists()
    assert (tmp_path / "claims" / "c_keep.json").exists()
    assert not (tmp_path / "_rejected" / "s_keep.json").exists()


def test_rescreen_matches_on_design_only(tmp_path):
    """A study with NO class but an excluded design subtype is ejected (the
    design-only path; class-before-design precedence is covered by the cascade
    test, which matches on class while design is None)."""
    (tmp_path / "studies").mkdir()
    write_node(_study("s_nr", study_class=None, study_design="narrative_review"),
               tmp_path / "studies" / "s_nr.json")
    out = rescreen_store(tmp_path, {"narrative_review"})
    assert out["rescreened"] == 1
    rej = read_node(tmp_path / "_rejected" / "s_nr.json")
    assert rej.relevance.reason == "excluded by study class: narrative_review"


def test_rescreen_also_ejects_from_queue(tmp_path):
    """A study in _queue/ (gated-but-pending) whose class is now excluded is
    ejected too, and removed from _queue/ — _queue is a parallel bucket."""
    (tmp_path / "_queue").mkdir()
    (tmp_path / "claims").mkdir()
    write_node(_study("s_q", study_class="preclinical_human", claims=["c_q"]),
               tmp_path / "_queue" / "s_q.json")
    write_node(_claim("c_q", "s_q"), tmp_path / "claims" / "c_q.json")
    out = rescreen_store(tmp_path, {"preclinical_human"})
    assert out["rescreened"] == 1 and out["claims_purged"] == 1
    assert not (tmp_path / "_queue" / "s_q.json").exists()
    assert (tmp_path / "_rejected" / "s_q.json").exists()
    assert not (tmp_path / "claims" / "c_q.json").exists()


def test_rescreen_noop_when_nothing_excluded(tmp_path):
    _seed(tmp_path)
    out = rescreen_store(tmp_path, {"non_research"})  # neither study matches
    assert out == {"rescreened": 0, "claims_purged": 0, "ejected": []}
    assert (tmp_path / "studies" / "s_pre.json").exists()
    assert (tmp_path / "claims" / "c_pre1.json").exists()


def test_rescreen_preserves_prior_judge_verdict(tmp_path):
    (tmp_path / "studies").mkdir()
    s = _study("s_judged", study_class="preclinical_human").model_copy(update={
        "relevance": Relevance(
            relevant=True, confidence=0.88, reason="topical", judged_against="s",
            backend="openrouter", model="a+b", prompt_version="screening-v1",
            decision_trace=[{"role": "reviewer_a", "outcome": "success"}],
            screened_at="2026-01-01T00:00:00+00:00", screening_method="judge")})
    write_node(s, tmp_path / "studies" / "s_judged.json")
    rescreen_store(tmp_path, {"preclinical_human"}, scope_label="lbl")
    rej = read_node(tmp_path / "_rejected" / "s_judged.json")
    assert rej.relevance.relevant is False
    assert rej.relevance.confidence == 0.88
    assert rej.relevance.reason.startswith("excluded by study class: preclinical_human")
    assert "topical" in rej.relevance.reason
    assert rej.relevance.decision_trace == [{"role": "reviewer_a", "outcome": "success"}]
    assert rej.relevance.backend == "openrouter" and rej.relevance.model == "a+b"
    # the rejection was made by the rescreen rule, not by the original judge:
    assert rej.relevance.screening_method == "rescreen_class_rule"
    assert rej.relevance.screened_at and rej.relevance.screened_at != "2026-01-01T00:00:00+00:00"


def test_rescreen_without_prior_keeps_legacy_reason_and_stamps_method(tmp_path):
    (tmp_path / "studies").mkdir()
    s = _study("s_bare", study_class="preclinical_human").model_copy(
        update={"relevance": Relevance()})
    write_node(s, tmp_path / "studies" / "s_bare.json")
    rescreen_store(tmp_path, {"preclinical_human"}, scope_label="lbl")
    rej = read_node(tmp_path / "_rejected" / "s_bare.json")
    assert rej.relevance.reason == "excluded by study class: preclinical_human"
    assert rej.relevance.screening_method == "rescreen_class_rule"
    assert rej.relevance.screened_at


def _agreed_class_study(sid, unconfirmed):
    """Stored class differs from the reviewers' class (PubMed won at intake)."""
    return _study(sid, study_class="observational").model_copy(update={
        "relevance": Relevance(relevant=True, confidence=0.9, reason="topical",
                               study_class="synthesis", unconfirmed_fields=unconfirmed)})


def test_rescreen_ejects_on_reviewer_agreed_class_stored_only_on_relevance(tmp_path):
    (tmp_path / "studies").mkdir()
    write_node(_agreed_class_study("s_agreed", []), tmp_path / "studies" / "s_agreed.json")
    out = rescreen_store(tmp_path, {"synthesis"}, scope_label="lbl")
    assert out["ejected"] == ["s_agreed"]
    rej = read_node(tmp_path / "_rejected" / "s_agreed.json")
    assert rej.study_class == "observational"        # stored class untouched
    assert rej.relevance.reason.startswith("excluded by study class: synthesis")


def test_rescreen_never_ejects_on_unconfirmed_reviewer_class(tmp_path):
    (tmp_path / "studies").mkdir()
    write_node(_agreed_class_study("s_single", ["study_class"]),
               tmp_path / "studies" / "s_single.json")
    out = rescreen_store(tmp_path, {"synthesis"}, scope_label="lbl")
    assert out == {"rescreened": 0, "claims_purged": 0, "ejected": []}
    assert (tmp_path / "studies" / "s_single.json").exists()


def _agreed_design_study(sid, unconfirmed):
    """Stored class/design don't match the exclusion; relevance carries a case_report design."""
    return _study(sid, study_class="observational", study_design="cohort").model_copy(update={
        "relevance": Relevance(relevant=True, confidence=0.9, reason="topical",
                               study_class="observational", study_design="case_report",
                               unconfirmed_fields=unconfirmed)})


def test_rescreen_ejects_on_reviewer_agreed_design_stored_only_on_relevance(tmp_path):
    (tmp_path / "studies").mkdir()
    write_node(_agreed_design_study("s_d_agreed", []), tmp_path / "studies" / "s_d_agreed.json")
    out = rescreen_store(tmp_path, {"case_report"}, scope_label="lbl")
    assert out["ejected"] == ["s_d_agreed"]


def test_rescreen_never_ejects_on_unconfirmed_reviewer_design(tmp_path):
    (tmp_path / "studies").mkdir()
    write_node(_agreed_design_study("s_d_single", ["study_design"]),
               tmp_path / "studies" / "s_d_single.json")
    out = rescreen_store(tmp_path, {"case_report"}, scope_label="lbl")
    assert out == {"rescreened": 0, "claims_purged": 0, "ejected": []}
    assert (tmp_path / "studies" / "s_d_single.json").exists()
