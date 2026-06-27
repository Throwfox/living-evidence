import httpx, respx
from citation_verify.models import CitationQuery
from citation_verify.sources import doi_org


@respx.mock
async def test_head_2xx_confirms_doi():
    respx.head("https://doi.org/10.1200/abc").mock(return_value=httpx.Response(200))
    rec = await doi_org.lookup(CitationQuery(
        raw="x", hints={"doi": "10.1200/abc", "year": 2020, "author": "Smith", "title": "X"},
    ))
    assert rec is not None and rec.doi == "10.1200/abc"


@respx.mock
async def test_head_403_paywall_still_valid():
    respx.head("https://doi.org/10.1200/abc").mock(return_value=httpx.Response(403))
    rec = await doi_org.lookup(CitationQuery(raw="x", hints={"doi": "10.1200/abc"}))
    assert rec is not None


@respx.mock
async def test_head_404_returns_none():
    respx.head("https://doi.org/10.1200/nope").mock(return_value=httpx.Response(404))
    rec = await doi_org.lookup(CitationQuery(raw="x", hints={"doi": "10.1200/nope"}))
    assert rec is None


async def test_no_doi_returns_none():
    rec = await doi_org.lookup(CitationQuery(raw="x", hints={}))
    assert rec is None
