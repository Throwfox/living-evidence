from datetime import datetime, UTC
from unittest.mock import AsyncMock, patch
import pytest


async def test_public_verify_returns_record(tmp_path, monkeypatch):
    # Reset module-level singleton so cache_dir picks up tmp_path
    import citation_verify
    citation_verify._verifier_singleton = None
    monkeypatch.setenv("OBSIDIAN_VAULT", str(tmp_path))
    (tmp_path / "config.json").write_text("{}")
    from citation_verify import config
    config.invalidate_cache()

    from citation_verify import verify, CanonicalRecord
    canonical = CanonicalRecord(
        pmid="38564681", doi="10.1200/JCO.23.01030", title="x",
        authors=["Unger JM"], year=2024, publication_type=["Journal Article"],
    )
    with patch("citation_verify.verifier.pubmed.lookup",
               new=AsyncMock(return_value=canonical)):
        rec = await verify("PMID:38564681")
    assert rec.status == "verified"


async def test_public_verify_batch(tmp_path, monkeypatch):
    import citation_verify
    citation_verify._verifier_singleton = None
    monkeypatch.setenv("OBSIDIAN_VAULT", str(tmp_path))
    (tmp_path / "config.json").write_text("{}")
    from citation_verify import config
    config.invalidate_cache()

    from citation_verify import verify_batch, CanonicalRecord
    canonical = CanonicalRecord(
        pmid="1", doi=None, title="x", authors=["A B"],
        year=2024, publication_type=["Journal Article"],
    )
    with patch("citation_verify.verifier.pubmed.lookup",
               new=AsyncMock(return_value=canonical)):
        results = await verify_batch(["PMID:1", "PMID:2", "PMID:3"])
    assert len(results) == 3


def test_format_citation_exported():
    from citation_verify import format_citation, CanonicalRecord
    rec = CanonicalRecord(
        pmid="1", title="t", authors=["X Y"], year=2024,
        publication_type=["Journal Article"],
    )
    out = format_citation(rec, style="nlm")
    assert "2024" in out
