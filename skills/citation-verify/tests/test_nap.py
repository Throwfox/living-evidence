from pathlib import Path

import httpx
import respx

from citation_verify.models import CitationQuery
from citation_verify.sources import nap

FIXTURES = Path(__file__).parent / "fixtures"


@respx.mock
async def test_iom2010_resolves():
    body = (FIXTURES / "nap_iom2010.html").read_text(encoding="utf-8")
    respx.get(url__regex=r"https?://(doi\.org|nap\.nationalacademies\.org).*").mock(
        return_value=httpx.Response(200, text=body)
    )
    rec = await nap.lookup(CitationQuery(raw="IOM 2010", hints={"doi": "10.17226/12900"}))
    assert rec is not None
    assert rec.year == 2010
    assert "Book" in rec.publication_type
    assert rec.doi == "10.17226/12900"


@respx.mock
async def test_non_nap_doi_returns_none():
    rec = await nap.lookup(CitationQuery(raw="x", hints={"doi": "10.1200/abc"}))
    assert rec is None
