"""Task 6: class-based screening + Layer-2 judge backstop tests.

Tests the re-ordered find_digest screening:
  Layer-1: reject if study_class is already known AND in excluded.
  Layer-2: after judge, adopt verdict.study_class when Layer-1 left it None;
           then re-screen on the resolved class; fail-OPEN if still None.
"""
from __future__ import annotations

import pytest

from living_evidence.tools.sources.records import SourceRecord
from living_evidence.tools.digest.gate import FakeGate
from living_evidence.tools.pipeline.find_digest import run_find_digest
from living_evidence.tools.schema.mdio import read_md
from living_evidence.tools.schema.models import Relevance
from living_evidence.tools.sources.design import resolve_excluded_tiers


def _gate_all_missing() -> FakeGate:
    """Gate that returns missing for everything — no study will be gated-in."""
    return FakeGate({})


# ---------------------------------------------------------------------------
# Test (a): preclinical_human (CD8+-style) — Layer-1 None, judge assigns class.
# Under rwd focus preclinical_human is excluded; study must land in _rejected/
# with study_class persisted.
# ---------------------------------------------------------------------------

def test_preclinical_judge_assigned_rejected_under_rwd(tmp_path):
    """A bare Journal Article whose study_class is unresolved by Layer-1 gets
    study_class="preclinical_human" from the judge. Under the rwd focus that
    class is excluded, so the study lands in _rejected/ (not studied/queued).
    The persisted study node has study_class == "preclinical_human".
    """
    excluded = resolve_excluded_tiers("rwd", None)
    assert "preclinical_human" in excluded  # sanity

    judged = []

    class FakeJudge:
        def judge(self, query, scope, title, abstract):
            judged.append(title)
            return Relevance(
                relevant=True,
                confidence=0.95,
                reason="molecular preclinical study",
                judged_against="s",
                study_class="preclinical_human",
                study_design=None,
            )

    recs = [
        SourceRecord(
            source="pubmed",
            venue_type="peer-reviewed-journal",
            pmid="80000001",
            doi="10.1/cd8",
            title="CD8+ T-cell response to GLP-1 in mouse xenograft model",
            year=2026,
            abstract="...",
            pub_types=["Journal Article"],
        ),
    ]
    gate = FakeGate({"pmid:80000001": {"status": "verified", "title": "...", "year": 2026}})

    result = run_find_digest(
        recs, [], gate=gate, store_dir=tmp_path,
        judge=FakeJudge(), query="glp-1 cancer", scope="s",
        excluded_tiers=excluded,
    )

    assert result["rejected"] == 1, f"Expected 1 rejected, got {result}"
    assert result["accepted"] == 0
    assert "CD8+ T-cell response to GLP-1 in mouse xenograft model" in judged

    rejected_files = list((tmp_path / "_rejected").glob("s_*.json"))
    assert len(rejected_files) == 1, "Expected exactly one rejected study file"
    rej = read_md(rejected_files[0])
    assert rej.study_class == "preclinical_human", (
        f"Expected study_class='preclinical_human', got {rej.study_class!r}"
    )
    assert rej.relevance is not None
    assert rej.relevance.relevant is False
    assert "preclinical_human" in (rej.relevance.reason or "")


# ---------------------------------------------------------------------------
# Test (b): News -> Layer-1 non_research -> rejected BEFORE judge (judge
# never called for it).
# ---------------------------------------------------------------------------

def test_news_rejected_before_judge(tmp_path):
    """pub_types=['News'] classifies Layer-1 as non_research.  Under the
    default excluded set (which includes non_research), the study is rejected
    deterministically before the judge is invoked.
    """
    judged = []

    class SpyJudge:
        def judge(self, query, scope, title, abstract):
            judged.append(title)
            return Relevance(relevant=True, confidence=1.0, reason="x", judged_against="s")

    recs = [
        SourceRecord(
            source="pubmed",
            venue_type="peer-reviewed-journal",
            pmid="80000002",
            doi="10.1/news",
            title="GLP-1 drug approved by FDA",
            year=2026,
            abstract="...",
            pub_types=["News"],
        ),
    ]
    gate = FakeGate({})

    result = run_find_digest(
        recs, [], gate=gate, store_dir=tmp_path,
        judge=SpyJudge(), query="glp-1 cancer", scope="s",
        # Use default excluded_tiers (should include non_research)
    )

    assert "GLP-1 drug approved by FDA" not in judged, (
        "Judge should never be called for a News article (Layer-1 non_research)"
    )
    assert result["rejected"] == 1
    assert result["accepted"] == 0

    rejected_files = list((tmp_path / "_rejected").glob("s_*.json"))
    assert len(rejected_files) == 1
    rej = read_md(rejected_files[0])
    assert rej.study_class == "non_research"
    assert rej.relevance is not None
    assert rej.relevance.relevant is False
    # Reason should mention the class
    assert "non_research" in (rej.relevance.reason or "") or "excluded" in (rej.relevance.reason or "")


# ---------------------------------------------------------------------------
# Test (c): fail-open — Layer-1 None + judge returns relevant=True with
# study_class=None (out-of-vocab / unresolved) -> study ACCEPTED (or queued
# per gate) and needs_review=True.
# ---------------------------------------------------------------------------

def test_fail_open_unresolved_class_kept_with_needs_review(tmp_path):
    """When Layer-1 returns None (bare Journal Article) AND the judge returns
    relevant=True but study_class=None (judge couldn't classify either), the
    study must be KEPT (not rejected) and have needs_review=True.
    """
    class UnresolvedJudge:
        def judge(self, query, scope, title, abstract):
            return Relevance(
                relevant=True,
                confidence=0.85,
                reason="relevant but class unknown",
                judged_against="s",
                study_class=None,
                study_design=None,
            )

    recs = [
        SourceRecord(
            source="pubmed",
            venue_type="peer-reviewed-journal",
            pmid="80000003",
            doi="10.1/unk",
            title="Novel study design with unclassifiable methodology",
            year=2026,
            abstract="...",
            pub_types=["Journal Article"],
        ),
    ]
    gate = FakeGate({"pmid:80000003": {"status": "verified", "title": "...", "year": 2026},
                     "doi:10.1/unk": {"status": "verified", "title": "...", "year": 2026}})

    result = run_find_digest(
        recs, [], gate=gate, store_dir=tmp_path,
        judge=UnresolvedJudge(), query="glp-1 cancer", scope="s",
    )

    # Study must NOT be rejected (fail-open)
    assert result["rejected"] == 0, f"Expected 0 rejected (fail-open), got {result}"
    # Study must be accepted or queued (gating may put it in queue if gate fails)
    assert result["accepted"] + result["queued"] == 1

    # Check needs_review is set
    all_files = (
        list((tmp_path / "studies").glob("s_*.json")) +
        list((tmp_path / "_queue").glob("s_*.json"))
    )
    assert len(all_files) == 1
    s = read_md(all_files[0])
    assert s.needs_review is True, "needs_review must be True for unresolved class"
    assert any(
        "unresolved" in r or "class" in r
        for r in s.review_reasons
    ), f"review_reasons should mention class resolution: {s.review_reasons}"
