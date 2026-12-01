from pathlib import Path
import httpx, respx
from citation_verify.models import CitationQuery
from citation_verify.sources import bookshelf

FIXTURES = Path(__file__).parent / "fixtures"


@respx.mock
async def test_efetch_by_nbk_id():
    """Original test — esearch returns empty, HTML scrape returns title from fixture."""
    respx.get(url__regex=r".*esearch.*").mock(
        return_value=httpx.Response(200, text='{"esearchresult":{"idlist":[]}}')
    )
    html_body = (FIXTURES / "bookshelf_html_NBK202108.html").read_bytes()
    respx.get(url__regex=r".*ncbi\.nlm\.nih\.gov/books/NBK202108.*").mock(
        return_value=httpx.Response(200, content=html_body)
    )
    rec = await bookshelf.lookup(CitationQuery(raw="NBK202108", hints={"nbk_id": "NBK202108"}))
    assert rec is not None
    assert rec.nbk_id == "NBK202108"
    assert "Book" in rec.publication_type


async def test_no_nbk_returns_none():
    rec = await bookshelf.lookup(CitationQuery(raw="x", hints={}))
    assert rec is None


@respx.mock
async def test_esearch_then_efetch_full_path():
    """ESearch returns UID, then EFetch returns BookDocument XML — full happy path."""
    respx.get(url__regex=r".*esearch.*NBK202108.*").mock(
        return_value=httpx.Response(200, text='{"esearchresult":{"idlist":["29900800"]}}')
    )
    body = (FIXTURES / "bookshelf_NBK202108.xml").read_text(encoding="utf-8")
    respx.get(url__regex=r".*efetch.*id=29900800.*").mock(
        return_value=httpx.Response(200, text=body)
    )
    rec = await bookshelf.lookup(CitationQuery(raw="x", hints={"nbk_id": "NBK202108"}))
    assert rec is not None
    assert rec.title  # title must be non-empty
    assert rec.nbk_id == "NBK202108"
    assert "Book" in rec.publication_type


@respx.mock
async def test_html_scrape_fallback():
    """When esearch + efetch return empty, HTML scrape extracts title from fixture."""
    respx.get(url__regex=r".*esearch.*").mock(
        return_value=httpx.Response(200, text='{"esearchresult":{"idlist":[]}}')
    )
    body = (FIXTURES / "bookshelf_html_NBK202108.html").read_bytes()
    respx.get(url__regex=r".*ncbi\.nlm\.nih\.gov/books/NBK202108.*").mock(
        return_value=httpx.Response(200, content=body)
    )
    rec = await bookshelf.lookup(CitationQuery(raw="x", hints={"nbk_id": "NBK202108"}))
    assert rec is not None
    assert "Implementing" in rec.title or "cancer" in rec.title.lower()


@respx.mock
async def test_chapter_esummary_uses_chapter_title_and_parent_container():
    respx.get(url__regex=r".*esearch.*NBK202101.*").mock(
        return_value=httpx.Response(200, text='{"esearchresult":{"idlist":["3099552"]}}')
    )
    respx.get(url__regex=r".*efetch.*id=3099552.*").mock(
        return_value=httpx.Response(200, text="<IdList><Id>3099552</Id></IdList>")
    )
    body = (FIXTURES / "bookshelf_chapter_NBK202101.json").read_text(encoding="utf-8")
    respx.get(url__regex=r".*esummary.*id=3099552.*").mock(
        return_value=httpx.Response(200, text=body)
    )

    rec = await bookshelf.lookup(CitationQuery(raw="NBK202101", hints={"nbk_id": "NBK202101"}))

    assert rec is not None
    assert rec.nbk_id == "NBK202101"
    assert rec.title == "THE NATIONAL ACADEMIES"
    assert rec.container_title == (
        "Implementing a National Cancer Clinical Trials System for the 21st Century: "
        "Second Workshop Summary"
    )
    assert "Chapter" in rec.publication_type


@respx.mock
async def test_html_scrape_chapter_uses_citation_title_and_inbook_container():
    respx.get(url__regex=r".*esearch.*").mock(
        return_value=httpx.Response(200, text='{"esearchresult":{"idlist":[]}}')
    )
    body = (FIXTURES / "bookshelf_chapter_NBK202101.html").read_bytes()
    respx.get(url__regex=r".*ncbi\.nlm\.nih\.gov/books/NBK202101.*").mock(
        return_value=httpx.Response(200, content=body)
    )

    rec = await bookshelf.lookup(CitationQuery(raw="NBK202101", hints={"nbk_id": "NBK202101"}))

    assert rec is not None
    assert rec.title == "THE NATIONAL ACADEMIES"
    assert rec.container_title == (
        "Implementing a National Cancer Clinical Trials System for the 21st Century: "
        "Second Workshop Summary"
    )
    assert "Chapter" in rec.publication_type


@respx.mock
async def test_html_scrape_uses_canonical_nbk_after_redirect():
    respx.get(url__regex=r".*esearch.*").mock(
        return_value=httpx.Response(200, text='{"esearchresult":{"idlist":[]}}')
    )
    body = (FIXTURES / "bookshelf_redirect.html").read_bytes()
    respx.get(url__regex=r".*ncbi\.nlm\.nih\.gov/books/NBKOLD.*").mock(
        return_value=httpx.Response(200, content=body)
    )

    rec = await bookshelf.lookup(CitationQuery(raw="NBKOLD", hints={"nbk_id": "NBKOLD"}))

    assert rec is not None
    assert rec.nbk_id == "NBK202101"
    assert rec.url == "https://www.ncbi.nlm.nih.gov/books/NBK202101/"


@respx.mock
async def test_isbn_lookup():
    """ISBN hint triggers esearch by ISBN, then efetch by UID returns record."""
    respx.get(url__regex=r".*esearch.*9780309214308.*").mock(
        return_value=httpx.Response(200, text='{"esearchresult":{"idlist":["29900800"]}}')
    )
    body = (FIXTURES / "bookshelf_NBK202108.xml").read_text(encoding="utf-8")
    respx.get(url__regex=r".*efetch.*id=29900800.*").mock(
        return_value=httpx.Response(200, text=body)
    )
    rec = await bookshelf.lookup(CitationQuery(raw="x", hints={"isbn": "9780309214308"}))
    assert rec is not None
    assert rec.title


def test_scrape_user_agent_uses_the_configured_contact(monkeypatch):
    from citation_verify import config
    from citation_verify.sources import bookshelf as bs
    monkeypatch.setattr(config, "section", lambda name: {"crossref_mailto": "team@example.org"})
    assert "mailto:team@example.org" in bs._scrape_headers()["User-Agent"]


def test_scrape_user_agent_has_no_contact_unless_configured(monkeypatch):
    from citation_verify import config
    from citation_verify.sources import bookshelf as bs
    monkeypatch.setattr(config, "section", lambda name: {})
    assert "mailto" not in bs._scrape_headers()["User-Agent"]
