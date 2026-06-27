"""P1.7 exit criterion: dual-reviewer + tiebreaker judge through the pipeline.

Proves end-to-end (injected `post`, no network):
  - a study where both reviewers agree IRRELEVANT is routed to _rejected/
  - a study where reviewers DISAGREE is decided by the tiebreaker, and a
    tiebreaker-RELEVANT verdict proceeds to the gate -> studies/
"""
import json

from living_evidence.agent.dual_reviewer_judge import DualReviewerRelevanceJudge
from living_evidence.tools.sources.records import SourceRecord
from living_evidence.tools.digest.gate import FakeGate
from living_evidence.tools.pipeline.find_digest import run_find_digest
from living_evidence.tools.schema.mdio import read_md

A = "anthropic/claude-haiku-4.5"
B = "google/gemini-3-flash-preview"
TB = "anthropic/claude-sonnet-4.6"


def _completion(relevant, conf, reason):
    inner = json.dumps({"relevant": relevant, "confidence": conf, "reason": reason})
    return json.dumps({"choices": [{"message": {"content": inner}}]}).encode()


def test_p1_7_exit_dual_judge_routing(tmp_path):
    records = [
        SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                     pmid="1", doi="10.1/agree", title="Off topic agreed",
                     year=2024, abstract="DISAGREE=no"),
        SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                     pmid="2", doi="10.1/split", title="Split decision",
                     year=2024, abstract="DISAGREE=yes"),
    ]
    gate = FakeGate({"pmid:2": {"status": "verified"}})

    def post(url, headers, body):
        b = json.loads(body)
        model = b["model"]
        # Abstract appears in b["messages"][-1]["content"] (the user message):
        # f"Scope: {target}\n\nTitle: {title}\nAbstract: {abstract}\n\nIs this study..."
        user = b["messages"][-1]["content"]
        split = "DISAGREE=yes" in user
        if not split:
            return _completion(False, 0.9, f"{model}-no")
        if model == A:
            return _completion(True, 0.9, "a-yes")
        if model == B:
            return _completion(False, 0.9, "b-no")
        return _completion(True, 0.95, "tb-yes")

    judge = DualReviewerRelevanceJudge(
        api_key="k", reviewer_a_model=A, reviewer_b_model=B,
        tiebreaker_model=TB, tiebreaker_enabled=True, post=post)

    result = run_find_digest(records, [], gate=gate, store_dir=tmp_path,
                             judge=judge, query="glp-1 cancer", scope="GLP-1 AND cancer")

    assert result["total"] == 2
    assert result["rejected"] == 1
    assert result["accepted"] == 1

    rejected = read_md(next((tmp_path / "_rejected").glob("s_*.json")))
    assert rejected.relevance.relevant is False

    accepted = read_md(next((tmp_path / "studies").glob("s_*.json")))
    assert accepted.relevance.relevant is True
    assert "TIEBREAK" in accepted.relevance.reason
    assert accepted.verification.status == "verified"
