from pathlib import Path
import httpx
import respx
import pytest

from citation_verify.models import CitationQuery
from citation_verify.sources import pubmed

FIXTURES = Path(__file__).parent / "fixtures"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@respx.mock
async def test_efetch_by_pmid_returns_canonical():
    respx.get(url__regex=r".*efetch.fcgi.*id=38564681.*").mock(
        return_value=httpx.Response(200, text=_read("pubmed_unger2024.xml"))
    )
    q = CitationQuery(raw="PMID:38564681", hints={"pmid": "38564681"})
    rec = await pubmed.lookup(q)
    assert rec is not None
    assert rec.pmid == "38564681"
    assert rec.doi.lower() == "10.1200/jco.23.01030"
    assert rec.year == 2024
    assert "Journal Article" in rec.publication_type
    assert any("Unger" in a for a in rec.authors)


@respx.mock
async def test_corrigendum_swaps_to_original_by_default():
    respx.get(url__regex=r".*efetch.*id=30445524.*").mock(
        return_value=httpx.Response(200, text=_read("pubmed_wong_corrigendum.xml"))
    )
    respx.get(url__regex=r".*efetch.*id=29394327.*").mock(
        return_value=httpx.Response(200, text=_read("pubmed_wong_original.xml"))
    )
    q = CitationQuery(raw="PMID:30445524", hints={"pmid": "30445524"})
    rec = await pubmed.lookup(q)
    assert rec is not None
    assert rec.pmid == "29394327"


@respx.mock
async def test_corrigendum_kept_when_prefer_corrigendum():
    respx.get(url__regex=r".*efetch.*id=30445524.*").mock(
        return_value=httpx.Response(200, text=_read("pubmed_wong_corrigendum.xml"))
    )
    q = CitationQuery(
        raw="PMID:30445524",
        hints={"pmid": "30445524"},
        prefer_corrigendum=True,
    )
    rec = await pubmed.lookup(q)
    assert rec is not None
    assert rec.pmid == "30445524"


@respx.mock
async def test_retracted_publication_flag():
    respx.get(url__regex=r".*efetch.*id=9500320.*").mock(
        return_value=httpx.Response(200, text=_read("pubmed_retracted_wakefield.xml"))
    )
    q = CitationQuery(raw="PMID:9500320", hints={"pmid": "9500320"})
    rec = await pubmed.lookup(q)
    assert rec is not None
    assert "Retracted Publication" in rec.publication_type


async def test_no_pmid_no_doi_no_title_returns_none():
    q = CitationQuery(raw="???", hints={})
    rec = await pubmed.lookup(q)
    assert rec is None


@respx.mock
async def test_title_search_when_doi_present_but_doi_field_fails():
    # DOI-field search returns empty; title fallback returns Unger PMID
    respx.get(url__regex=r".*esearch.*").mock(
        side_effect=[
            httpx.Response(200, text='{"esearchresult":{"idlist":[]}}'),  # DOI field empty
            httpx.Response(200, text=_read("pubmed_esearch_unger.json")),  # title search
        ]
    )
    respx.get(url__regex=r".*efetch.*id=38564681.*").mock(
        return_value=httpx.Response(200, text=_read("pubmed_unger2024.xml"))
    )
    q = CitationQuery(
        raw="Unger 2024 Patterns of Trial Enrollment",
        hints={
            "doi": "10.1200/JCO.23.01030",
            "author": "Unger",
            "year": 2024,
            "title": "Patterns of Trial Enrollment",
        },
    )
    rec = await pubmed.lookup(q)
    assert rec is not None
    assert rec.pmid == "38564681"
