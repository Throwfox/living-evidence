import json

from living_evidence.agent.dual_reviewer_judge import DualReviewerRelevanceJudge
from living_evidence.tools.digest.gate import FakeGate
from living_evidence.tools.find.relevance import FakeJudge
from living_evidence.tools.pipeline.find_digest import run_find_digest
from living_evidence.tools.schema.mdio import read_md
from living_evidence.tools.schema.models import Relevance
from living_evidence.tools.sources.design import _code_for
from living_evidence.tools.sources.records import SourceRecord


def _rec(pmid, title, pub_types=("Journal Article",)):
    return SourceRecord(source="pubmed", venue_type="peer-reviewed-journal", pmid=pmid,
                        doi=f"10.1/{pmid}", title=title, year=2026, abstract="abs",
                        pub_types=list(pub_types))


def _ok_gate(pmid, title):
    return FakeGate({f"pmid:{pmid}": {"status": "verified", "title": title, "year": 2026}})


def _only(path):
    return [read_md(p) for p in path.glob("s_*.json")]


def test_reviewer_class_rejects_even_when_pubmed_classified(tmp_path):
    t = "A case report of semaglutide"            # Layer 1 -> observational/case_report
    judge = FakeJudge({t: Relevance(relevant=True, confidence=0.9, reason="on topic",
                                    judged_against="s", study_class="synthesis")})
    res = run_find_digest([_rec("1", t, ["Case Reports"])], [], gate=_ok_gate("1", t),
                          store_dir=tmp_path, judge=judge, query="q", scope="s",
                          excluded_tiers={"synthesis"})
    assert res["rejected"] == 1 and res["accepted"] == 0
    rej = _only(tmp_path / "_rejected")[0]
    assert rej.study_class == "observational"      # deterministic class is not overwritten
    assert "synthesis" in rej.relevance.reason and "reviewer-assessed" in rej.relevance.reason
    assert "observational" in rej.relevance.reason  # deterministic class recorded for the auditor


def test_rejection_preserves_judge_output_and_audit_fields(tmp_path):
    t = "Preclinical thing"
    trace = [{"role": "reviewer_a", "outcome": "success"}, {"role": "reviewer_b", "outcome": "success"}]
    judge = FakeJudge({t: Relevance(relevant=True, confidence=0.77, reason="topical",
                                    judged_against="s", study_class="preclinical_animal",
                                    backend="openrouter", model="a+b", prompt_version="screening-v1",
                                    decision_trace=trace)})
    run_find_digest([_rec("2", t)], [], gate=_ok_gate("2", t), store_dir=tmp_path,
                    judge=judge, query="q", scope="s", excluded_tiers={"preclinical_animal"})
    rej = _only(tmp_path / "_rejected")[0]
    assert rej.relevance.relevant is False
    assert rej.relevance.confidence == 0.77
    assert "topical" in rej.relevance.reason
    assert rej.relevance.reason.startswith("excluded by study class: preclinical_animal")
    assert rej.relevance.decision_trace == trace          # judge audit trail survives the rejection
    assert rej.relevance.backend == "openrouter" and rej.relevance.model == "a+b"
    assert rej.relevance.screening_method == "judge_class_rule"
    assert rej.relevance.screened_at


def test_layer1_rejection_keeps_exact_legacy_reason_and_method(tmp_path):
    t = "A randomized trial of X"
    res = run_find_digest([_rec("3", t, ["Randomized Controlled Trial"])], [],
                          gate=_ok_gate("3", t), store_dir=tmp_path,
                          judge=None, query="q", scope="s", excluded_tiers={"interventional"})
    assert res["rejected"] == 1
    rel = _only(tmp_path / "_rejected")[0].relevance
    assert rel.reason == "excluded by study class: interventional"
    assert rel.screening_method == "design_rule" and rel.screened_at


def test_queued_study_keeps_review_flags(tmp_path):
    t = "Low confidence cohort"
    judge = FakeJudge({t: Relevance(relevant=True, confidence=0.5, reason="meh",
                                    judged_against="s", study_class="observational")})
    res = run_find_digest([_rec("4", t)], [], gate=FakeGate({}),      # unverifiable -> queue
                          store_dir=tmp_path, judge=judge, query="q", scope="s",
                          excluded_tiers=set())
    assert res["queued"] == 1
    q = _only(tmp_path / "_queue")[0]
    assert q.needs_review is True
    assert any("low confidence" in r for r in q.review_reasons)


def test_judge_flags_reach_review_reasons(tmp_path):
    t = "Single reviewer cohort"
    judge = FakeJudge({t: Relevance(relevant=True, confidence=0.95, reason="ok",
                                    judged_against="s", study_class="observational",
                                    flags=["single reviewer (reviewer B unreachable)"])})
    run_find_digest([_rec("5", t)], [], gate=_ok_gate("5", t), store_dir=tmp_path,
                    judge=judge, query="q", scope="s", excluded_tiers=set())
    s = _only(tmp_path / "studies")[0]
    assert s.needs_review is True
    assert "single reviewer (reviewer B unreachable)" in s.review_reasons


def test_no_duplicate_review_reasons(tmp_path):
    t = "Unresolved class cohort"
    judge = FakeJudge({t: Relevance(relevant=True, confidence=0.5, reason="meh", judged_against="s")})
    run_find_digest([_rec("6", t)], [], gate=_ok_gate("6", t), store_dir=tmp_path,
                    judge=judge, query="q", scope="s", excluded_tiers=set())
    s = _only(tmp_path / "studies")[0]
    assert len(s.review_reasons) == len(set(s.review_reasons))


def test_single_reviewer_outage_end_to_end_is_flagged_not_rejected(tmp_path):
    """Real DualReviewerRelevanceJudge with reviewer B down: the study is kept
    (never rejected on one reviewer, even though the
    withheld class is excluded) and the flag reaches review_reasons."""
    t = "End to end cohort"
    A, B = "model-a", "model-b"

    def post(url, headers, body):
        if json.loads(body)["model"] == B:
            raise OSError("down")
        verdict = {"relevant": False, "confidence": 0.99, "reason": "a-no",
                   "study_class": "observational", "study_design": "cohort"}
        return json.dumps({"choices": [{"message": {"content": json.dumps(verdict)}}]}).encode()

    judge = DualReviewerRelevanceJudge(api_key="k", reviewer_a_model=A, reviewer_b_model=B,
                                       tiebreaker_model=None, tiebreaker_enabled=False, post=post)
    res = run_find_digest([_rec("7", t)], [], gate=_ok_gate("7", t), store_dir=tmp_path,
                          judge=judge, query="q", scope="s",
                          excluded_tiers={"observational"})
    assert res["rejected"] == 0 and res["accepted"] == 1
    s = _only(tmp_path / "studies")[0]
    assert s.relevance.relevant is None
    assert s.needs_review is True
    assert any("single reviewer" in r for r in s.review_reasons)


# ---------------------------------------------------------------------------
# D1 refinement: a class/design supplied by only ONE reviewer never excludes.
# ---------------------------------------------------------------------------

def test_unconfirmed_excluded_class_does_not_reject_pubmed_classified_study(tmp_path):
    t = "A case report of semaglutide"            # Layer 1 -> observational/case_report
    judge = FakeJudge({t: Relevance(relevant=True, confidence=0.95, reason="on topic",
                                    judged_against="s", study_class="synthesis",
                                    unconfirmed_fields=["study_class"])})
    res = run_find_digest([_rec("20", t, ["Case Reports"])], [], gate=_ok_gate("20", t),
                          store_dir=tmp_path, judge=judge, query="q", scope="s",
                          excluded_tiers={"synthesis"})
    assert res["rejected"] == 0 and res["accepted"] == 1
    s = _only(tmp_path / "studies")[0]
    assert s.study_class == "observational"
    assert s.needs_review is True
    assert any("supplied by one reviewer only" in r and "synthesis" in r
               for r in s.review_reasons)
    assert len(s.review_reasons) == len(set(s.review_reasons))


def test_unconfirmed_excluded_class_is_not_adopted_on_unclassified_study(tmp_path):
    t = "An untyped paper about semaglutide"      # Layer 1 -> unclassified
    judge = FakeJudge({t: Relevance(relevant=True, confidence=0.95, reason="on topic",
                                    judged_against="s", study_class="synthesis",
                                    study_design="meta_analysis",
                                    unconfirmed_fields=["study_class", "study_design"])})
    res = run_find_digest([_rec("21", t)], [], gate=_ok_gate("21", t), store_dir=tmp_path,
                          judge=judge, query="q", scope="s", excluded_tiers={"synthesis"})
    assert res["rejected"] == 0 and res["accepted"] == 1
    s = _only(tmp_path / "studies")[0]
    assert s.study_class is None and s.study_design is None     # never adopted
    assert s.relevance.study_class == "synthesis"               # kept on the verdict
    assert any("study class unresolved" in r for r in s.review_reasons)
    assert sum("supplied by one reviewer only" in r for r in s.review_reasons) == 1
    assert len(s.review_reasons) == len(set(s.review_reasons))


def test_unconfirmed_excluded_class_survives_to_queued_study(tmp_path):
    t = "A case report of semaglutide"
    judge = FakeJudge({t: Relevance(relevant=True, confidence=0.95, reason="on topic",
                                    judged_against="s", study_class="synthesis",
                                    unconfirmed_fields=["study_class"])})
    res = run_find_digest([_rec("22", t, ["Case Reports"])], [], gate=FakeGate({}),
                          store_dir=tmp_path, judge=judge, query="q", scope="s",
                          excluded_tiers={"synthesis"})
    assert res["queued"] == 1 and res["rejected"] == 0
    q = _only(tmp_path / "_queue")[0]
    assert q.needs_review is True
    assert any("supplied by one reviewer only" in r for r in q.review_reasons)


def test_confirmed_excluded_class_still_rejects(tmp_path):
    """Regression guard: with nothing unconfirmed the reviewer class still excludes."""
    t = "A case report of semaglutide"
    judge = FakeJudge({t: Relevance(relevant=True, confidence=0.95, reason="on topic",
                                    judged_against="s", study_class="synthesis",
                                    unconfirmed_fields=[])})
    res = run_find_digest([_rec("23", t, ["Case Reports"])], [], gate=_ok_gate("23", t),
                          store_dir=tmp_path, judge=judge, query="q", scope="s",
                          excluded_tiers={"synthesis"})
    assert res["rejected"] == 1 and res["accepted"] == 0
    assert "reviewer-assessed" in _only(tmp_path / "_rejected")[0].relevance.reason


def test_unconfirmed_class_not_excluded_is_skipped_without_policy_flag(tmp_path):
    t = "An untyped paper about semaglutide"
    judge = FakeJudge({t: Relevance(relevant=True, confidence=0.95, reason="on topic",
                                    judged_against="s", study_class="observational",
                                    study_design="cohort", unconfirmed_fields=["study_class"])})
    res = run_find_digest([_rec("24", t)], [], gate=_ok_gate("24", t), store_dir=tmp_path,
                          judge=judge, query="q", scope="s", excluded_tiers={"synthesis"})
    assert res["accepted"] == 1 and res["rejected"] == 0
    s = _only(tmp_path / "studies")[0]
    assert s.study_class is None
    assert not any("excluded by policy" in r for r in s.review_reasons)
    assert not any("supplied by one reviewer only" in r for r in s.review_reasons)


def test_single_sourced_class_end_to_end_is_not_rejected(tmp_path):
    """Real dual judge: reviewer A returns an out-of-vocabulary class (-> None),
    B returns the excluded 'synthesis'. One model alone must not exclude."""
    t = "A case report of semaglutide"
    A, B = "model-a", "model-b"

    def post(url, headers, body):
        model = json.loads(body)["model"]
        verdict = {"relevant": True, "confidence": 0.95, "reason": f"{model}-yes",
                   "study_class": "not_a_real_class" if model == A else "synthesis"}
        return json.dumps({"choices": [{"message": {"content": json.dumps(verdict)}}]}).encode()

    judge = DualReviewerRelevanceJudge(api_key="k", reviewer_a_model=A, reviewer_b_model=B,
                                       tiebreaker_model=None, tiebreaker_enabled=False, post=post)
    res = run_find_digest([_rec("25", t, ["Case Reports"])], [], gate=_ok_gate("25", t),
                          store_dir=tmp_path, judge=judge, query="q", scope="s",
                          excluded_tiers={"synthesis"})
    assert res["rejected"] == 0 and res["accepted"] == 1
    s = _only(tmp_path / "studies")[0]
    assert s.study_class == "observational"
    assert s.relevance.unconfirmed_fields == ["study_class"]
    assert any("supplied by one reviewer only" in r for r in s.review_reasons)


def test_irrelevant_verdict_with_unconfirmed_excluded_class_is_not_flagged_kept(tmp_path):
    """A study rejected as off-topic must not be persisted with a 'kept for review' reason."""
    cases = [("30", "A case report of semaglutide", ["Case Reports"]),     # PubMed-classified
             ("31", "An untyped paper about semaglutide", ["Journal Article"])]  # unclassified
    for pmid, t, pub_types in cases:
        judge = FakeJudge({t: Relevance(relevant=False, confidence=0.9, reason="off topic",
                                        judged_against="s", study_class="synthesis",
                                        unconfirmed_fields=["study_class"])})
        res = run_find_digest([_rec(pmid, t, pub_types)], [], gate=_ok_gate(pmid, t),
                              store_dir=tmp_path, judge=judge, query="q", scope="s",
                              excluded_tiers={"synthesis"})
        assert res["rejected"] == 1 and res["accepted"] == 0
    rejected = _only(tmp_path / "_rejected")
    assert len(rejected) == 2
    for rej in rejected:
        assert rej.needs_review is False
        assert not any("kept for review" in r or "supplied by one reviewer only" in r
                       for r in rej.review_reasons)


def test_unconfirmed_excluded_design_is_neither_adopted_nor_coded(tmp_path):
    t = "An untyped paper about semaglutide"      # Layer 1 -> unclassified
    judge = FakeJudge({t: Relevance(relevant=True, confidence=0.95, reason="on topic",
                                    judged_against="s", study_class="observational",
                                    study_design="case_report",
                                    unconfirmed_fields=["study_design"])})
    res = run_find_digest([_rec("32", t)], [], gate=_ok_gate("32", t), store_dir=tmp_path,
                          judge=judge, query="q", scope="s", excluded_tiers={"case_report"})
    assert res["rejected"] == 0 and res["accepted"] == 1
    s = _only(tmp_path / "studies")[0]
    assert s.study_class == "observational"
    assert s.study_design is None                                  # not adopted
    assert s.design_code == _code_for("observational", None)       # class-only code
    assert any("case_report" in r and "supplied by one reviewer only" in r
               for r in s.review_reasons)
