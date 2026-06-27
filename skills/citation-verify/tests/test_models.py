from datetime import datetime, UTC
from pathlib import Path
import pytest
from citation_verify.models import (
    CitationQuery, CanonicalRecord, VerificationRecord,
)


def test_citation_query_minimum():
    q = CitationQuery(raw="Unger 2024 JCO")
    assert q.raw == "Unger 2024 JCO"
    assert q.hints == {}
    assert q.prefer_corrigendum is False


def test_citation_query_with_hints():
    q = CitationQuery(
        raw="PMID:38564681",
        hints={"pmid": "38564681"},
        source_path=Path("/tmp/draft.md"),
        source_line=42,
    )
    assert q.hints["pmid"] == "38564681"


def test_canonical_record_minimum():
    r = CanonicalRecord(
        title="Some Paper",
        authors=["Unger JM"],
        year=2024,
        publication_type=["Journal Article"],
    )
    assert r.pmid is None
    assert r.publication_type == ["Journal Article"]


def test_verification_record_status_literal():
    q = CitationQuery(raw="x")
    v = VerificationRecord(
        query=q,
        status="verified",
        canonical=None,
        source_of_truth="pubmed",
        confidence="high",
        warnings=[],
        diff=None,
        cache_hit=False,
        fetched_at=datetime.now(UTC),
    )
    assert v.status == "verified"


def test_verification_record_rejects_legacy_statuses():
    """retracted/corrigendum/preprint/withdrawn are now publication_type flags,
    not VerificationRecord statuses."""
    q = CitationQuery(raw="x")
    with pytest.raises(ValueError):
        VerificationRecord(
            query=q, status="retracted", canonical=None,
            source_of_truth=None, confidence="low",
            warnings=[], diff=None, cache_hit=False,
            fetched_at=datetime.now(UTC),
        )
