"""Tests for citation_verify.sources.crossref.

Fixture substitution note: the originally specified medRxiv DOI
10.1101/2020.03.30.20048819 returned 404 from Crossref at fixture-capture time.
Substitute used: 10.1101/2020.02.07.937862 (bioRxiv SARS-CoV-2 related-coronavirus
preprint, posted-content type confirmed 2026-05-23).
"""
from pathlib import Path
import httpx
import respx
from citation_verify.models import CitationQuery
from citation_verify.sources import crossref

FIXTURES = Path(__file__).parent / "fixtures"

# Substitute DOI used for preprint fixture (original 10.1101/2020.03.30.20048819 was 404)
PREPRINT_DOI = "10.1101/2020.02.07.937862"


def _read(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


@respx.mock
async def test_doi_lookup_returns_canonical():
    respx.get("https://api.crossref.org/works/10.1200/op-25-00233").mock(
        return_value=httpx.Response(200, text=_read("crossref_asco2025.json"))
    )
    q = CitationQuery(raw="DOI:10.1200/op-25-00233", hints={"doi": "10.1200/op-25-00233"})
    rec = await crossref.lookup(q)
    assert rec is not None and rec.doi.lower() == "10.1200/op-25-00233"


@respx.mock
async def test_preprint_marked():
    respx.get(f"https://api.crossref.org/works/{PREPRINT_DOI}").mock(
        return_value=httpx.Response(200, text=_read("crossref_medrxiv_preprint.json"))
    )
    rec = await crossref.lookup(CitationQuery(raw="x", hints={"doi": PREPRINT_DOI}))
    assert rec is not None and "Preprint" in rec.publication_type


async def test_no_doi_no_title_returns_none():
    rec = await crossref.lookup(CitationQuery(raw="x", hints={}))
    assert rec is None


@respx.mock
async def test_sends_polite_pool_user_agent(monkeypatch):
    from citation_verify import config
    monkeypatch.setattr(config, "section", lambda name: {"crossref_mailto": "bianji@iu.edu"})
    route = respx.get("https://api.crossref.org/works/10.1200/op-25-00233").mock(
        return_value=httpx.Response(200, text=_read("crossref_asco2025.json"))
    )
    await crossref.lookup(CitationQuery(raw="x", hints={"doi": "10.1200/op-25-00233"}))
    assert "mailto:bianji@iu.edu" in route.calls[0].request.headers.get("User-Agent", "")
