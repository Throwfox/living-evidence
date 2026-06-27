import pytest
from living_evidence.tools.sources.records import SourceRecord
from living_evidence.tools.digest.gate import FakeGate
from living_evidence.tools.pipeline.find_digest import run_find_digest
from living_evidence.tools.schema.mdio import read_md
from living_evidence.tools.sources.design import resolve_excluded_tiers


def test_rwd_excludes_interventional_class():
    # Task 4: rwd preset now excludes the interventional study_class token.
    excluded = resolve_excluded_tiers("rwd", None)
    assert "interventional" in excluded
    assert "observational" not in excluded


def test_rwd_pipeline_screens_interventional(tmp_path):
    # End-to-end: once Task 6 wires study_class into find_digest, an interventional
    # trial should be rejected by design screen and the cohort accepted.
    excluded = resolve_excluded_tiers("rwd", None)

    judged = []

    class SpyJudge:
        def judge(self, query, scope, title, abstract):
            from living_evidence.tools.schema.models import Relevance
            judged.append(title)
            return Relevance(relevant=True, confidence=1.0, reason="x",
                             judged_against="s")

    recs = [
        # Interventional trial -> classifies to interventional -> excluded under rwd.
        SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                     pmid="70000001", doi="10.1/rct",
                     title="GLP-1 RA in cancer: a randomized trial",
                     year=2026, abstract="...",
                     pub_types=["Randomized Controlled Trial"]),
        # Observational cohort -> classifies to observational -> kept.
        SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                     pmid="70000002", doi="10.1/coh",
                     title="GLP-1 cancer cohort study",
                     year=2026, abstract="...",
                     pub_types=["Journal Article"]),
    ]
    gate = FakeGate({
        "pmid:70000002": {"status": "verified", "title": "GLP-1 cancer cohort study", "year": 2026},
        "doi:10.1/coh": {"status": "verified", "title": "GLP-1 cancer cohort study", "year": 2026},
    })

    result = run_find_digest(recs, [], gate=gate, store_dir=tmp_path,
                             judge=SpyJudge(), query="glp-1 cancer", scope="s",
                             excluded_tiers=excluded)

    # The interventional study is design-rejected up front; the judge never saw it.
    assert "GLP-1 RA in cancer: a randomized trial" not in judged
    assert "GLP-1 cancer cohort study" in judged
    assert result["rejected"] == 1 and result["accepted"] == 1

    rejected = [read_md(p) for p in (tmp_path / "_rejected").glob("s_*.json")]
    assert len(rejected) == 1
    rej = rejected[0]
    assert rej.relevance.relevant is False
    assert "interventional" in rej.relevance.reason

    # The observational study was NOT design-rejected.
    accepted = [read_md(p) for p in (tmp_path / "studies").glob("s_*.json")]
    assert len(accepted) == 1
    assert "design type" not in (accepted[0].relevance.reason or "")
