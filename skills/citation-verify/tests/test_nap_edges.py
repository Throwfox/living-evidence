import httpx
import respx

from citation_verify.models import CitationQuery
from citation_verify.sources import nap


@respx.mock
async def test_missing_citation_publication_date_falls_back():
    html = """
    <html>
      <head><meta property="og:title" content="Obscure Consensus Report" /></head>
      <body>
        <p>National Academies of Sciences, Engineering, and Medicine.  2022. Obscure Consensus Report. Washington, DC: The National Academies Press.</p>
      </body>
    </html>
    """
    respx.get(url__regex=r"https?://doi\.org/10\.17226/99999").mock(
        return_value=httpx.Response(200, text=html)
    )

    rec = await nap.lookup(CitationQuery(raw="NAP 2022", hints={"doi": "10.17226/99999"}))

    assert rec is not None
    assert rec.title == "Obscure Consensus Report"
    assert rec.year == 2022
    assert rec.authors == ["National Academies of Sciences, Engineering, and Medicine"]


@respx.mock
async def test_no_title_at_all_returns_partial_record():
    html = """
    <html>
      <body><p>National Academies Press.  2019. Washington, DC: The National Academies Press.</p></body>
    </html>
    """
    respx.get(url__regex=r"https?://doi\.org/10\.17226/88888").mock(
        return_value=httpx.Response(200, text=html)
    )

    rec = await nap.lookup(CitationQuery(raw="NAP 2019", hints={"doi": "10.17226/88888"}))

    assert rec is not None
    assert rec.title == ""
    assert rec.year == 2019
    assert rec.doi == "10.17226/88888"
