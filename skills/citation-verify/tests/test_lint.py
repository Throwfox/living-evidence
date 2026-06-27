from datetime import datetime, UTC
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from citation_verify.lint import LintViolation, lint_file
from citation_verify.models import CanonicalRecord, VerificationRecord, CitationQuery


def _verified(label="Unger 2024 JCO", pmid="38564681"):
    return VerificationRecord(
        query=CitationQuery(raw=label, hints={"pmid": pmid}),
        status="verified",
        canonical=CanonicalRecord(
            pmid=pmid, doi="10.1200/JCO.23.01030", title="t",
            authors=["Unger JM"], year=2024,
            publication_type=["Journal Article"],
        ),
        source_of_truth="pubmed", confidence="high",
        warnings=[], diff=None, cache_hit=False,
        fetched_at=datetime.now(UTC),
    )


async def test_v1_first_appearance_lacks_identifier(tmp_path):
    md = tmp_path / "x.md"
    md.write_text("First mention [Unger 2024 JCO].")
    with patch("citation_verify.lint.verify", new=AsyncMock(return_value=_verified())):
        violations = await lint_file(md)
    assert any(v.rule == "V1" for v in violations)


async def test_v1_passes_with_identifier(tmp_path):
    md = tmp_path / "x.md"
    md.write_text("First mention [Unger 2024 JCO (PMID:38564681)].")
    with patch("citation_verify.lint.verify", new=AsyncMock(return_value=_verified())):
        violations = await lint_file(md)
    assert not any(v.rule == "V1" for v in violations)


async def test_v2_identifier_doesnt_resolve(tmp_path):
    md = tmp_path / "x.md"
    md.write_text("First [Smith 2019 (PMID:99999999)].")
    missing = VerificationRecord(
        query=CitationQuery(raw="Smith 2019", hints={"pmid": "99999999"}),
        status="missing", canonical=None, source_of_truth=None,
        confidence="low", warnings=[], diff=None, cache_hit=False,
        fetched_at=datetime.now(UTC),
    )
    with patch("citation_verify.lint.verify", new=AsyncMock(return_value=missing)):
        violations = await lint_file(md)
    assert any(v.rule == "V2" for v in violations)


async def test_v3_label_collision(tmp_path):
    md = tmp_path / "x.md"
    md.write_text(
        "[Hay 2014 (PMID:24406927)] and later [Hay 2014 (PMID:24406928)]."
    )
    async def side_effect(q, **kw):
        if q.hints.get("pmid") == "24406927":
            return _verified("Hay 2014", pmid="24406927")
        return _verified("Hay 2014", pmid="24406928")
    with patch("citation_verify.lint.verify", new=AsyncMock(side_effect=side_effect)):
        violations = await lint_file(md)
    assert any(v.rule == "V3" for v in violations)


async def test_v6_inline_no_reflist_entry(tmp_path):
    md = tmp_path / "x.md"
    md.write_text(
        "Inline [Unger 2024 JCO (PMID:38564681)] and missing "
        "[Hay 2014 Nat Biotechnol (PMID:24406927)].\n\n"
        "## References\n\n"
        "1. Unger 2024 JCO PMID:38564681\n"
    )

    async def side_effect(q, **kw):
        pmid = q.hints.get("pmid") or "38564681"
        return _verified(q.raw, pmid=pmid)

    with patch("citation_verify.lint.verify", new=AsyncMock(side_effect=side_effect)):
        violations = await lint_file(md)

    assert any(
        v.rule == "V6"
        and v.severity == "FAIL"
        and "Hay 2014" in v.label
        for v in violations
    )


async def test_v7_mixed_format(tmp_path):
    md = tmp_path / "x.md"
    md.write_text(
        "Numeric [1] (PMID:38564681) and author-year "
        "[Hay 2014 Nat Biotechnol (PMID:24406927)]."
    )
    with patch("citation_verify.lint.verify", new=AsyncMock(return_value=_verified())):
        violations = await lint_file(md)

    assert any(v.rule == "V7" and v.severity == "FAIL" for v in violations)


async def test_v8_retracted_warning(tmp_path):
    md = tmp_path / "x.md"
    md.write_text("[Wakefield 1998 (PMID:9500320)].")
    retracted_record = _verified("Wakefield 1998", pmid="9500320")
    retracted_record.canonical.publication_type = ["Journal Article", "Retracted Publication"]
    with patch("citation_verify.lint.verify", new=AsyncMock(return_value=retracted_record)):
        violations = await lint_file(md)
    assert any(v.rule == "V8" and v.severity == "WARN" for v in violations)
