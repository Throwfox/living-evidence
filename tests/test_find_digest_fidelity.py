import json

from living_evidence.agent.dual_reviewer_judge import DualReviewerRelevanceJudge
from living_evidence.tools.digest.gate import FakeGate
from living_evidence.tools.find.relevance import FakeJudge
from living_evidence.tools.pipeline.find_digest import run_find_digest
from living_evidence.tools.schema.mdio import read_md
from living_evidence.tools.schema.models import Relevance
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
