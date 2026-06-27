from datetime import datetime, UTC
from unittest.mock import AsyncMock, patch

import pytest

from citation_verify.models import CanonicalRecord, CitationQuery, VerificationRecord
from citation_verify.verifier import Verifier


def _canonical(**kw):
    base = dict(
        pmid="38564681", doi="10.1200/JCO.23.01030",
        title="x", authors=["Unger JM"], year=2024,
        publication_type=["Journal Article"],
    )
    base.update(kw)
    return CanonicalRecord(**base)


@pytest.fixture
def verifier(tmp_path):
    return Verifier(cache_dir=tmp_path)


async def test_pubmed_hit_short_circuits_chain(verifier):
    with patch("citation_verify.verifier.pubmed.lookup", new=AsyncMock(return_value=_canonical())) as p, \
         patch("citation_verify.verifier.crossref.lookup", new=AsyncMock()) as c, \
         patch("citation_verify.verifier.nap.lookup", new=AsyncMock()) as n:
        rec = await verifier.verify(CitationQuery(raw="PMID:38564681", hints={"pmid": "38564681"}))
        assert rec.status == "verified"
        assert rec.source_of_truth == "pubmed"
        p.assert_awaited_once()
        c.assert_not_awaited()
        n.assert_not_awaited()


async def test_falls_through_to_crossref_on_pubmed_miss(verifier):
    with patch("citation_verify.verifier.pubmed.lookup", new=AsyncMock(return_value=None)), \
         patch("citation_verify.verifier.crossref.lookup", new=AsyncMock(return_value=_canonical())):
        rec = await verifier.verify(CitationQuery(raw="x", hints={"doi": "10.1200/x"}))
        assert rec.status == "verified"
        assert rec.source_of_truth == "crossref"


async def test_nap_used_for_nap_prefix(verifier):
    nap_record = _canonical(pmid=None, doi="10.17226/12900", year=2010,
                             publication_type=["Book"])
    with patch("citation_verify.verifier.pubmed.lookup", new=AsyncMock(return_value=None)), \
         patch("citation_verify.verifier.crossref.lookup", new=AsyncMock(return_value=None)), \
         patch("citation_verify.verifier.nap.lookup", new=AsyncMock(return_value=nap_record)):
        rec = await verifier.verify(CitationQuery(raw="IOM 2010", hints={"doi": "10.17226/12900"}))
        assert rec.source_of_truth == "nap"


async def test_doi_org_fallback_yields_inferred(verifier):
    inferred_canonical = _canonical(pmid=None, publication_type=[])
    with patch("citation_verify.verifier.pubmed.lookup", new=AsyncMock(return_value=None)), \
         patch("citation_verify.verifier.crossref.lookup", new=AsyncMock(return_value=None)), \
         patch("citation_verify.verifier.nap.lookup", new=AsyncMock(return_value=None)), \
         patch("citation_verify.verifier.bookshelf.lookup", new=AsyncMock(return_value=None)), \
         patch("citation_verify.verifier.doi_org.lookup", new=AsyncMock(return_value=inferred_canonical)):
        rec = await verifier.verify(CitationQuery(raw="x", hints={"doi": "10.1200/x"}))
        assert rec.status == "inferred"
        assert rec.confidence == "low"


async def test_all_sources_miss_returns_stub_when_no_hints(verifier):
    with patch("citation_verify.verifier.pubmed.lookup", new=AsyncMock(return_value=None)), \
         patch("citation_verify.verifier.crossref.lookup", new=AsyncMock(return_value=None)), \
         patch("citation_verify.verifier.nap.lookup", new=AsyncMock(return_value=None)), \
         patch("citation_verify.verifier.bookshelf.lookup", new=AsyncMock(return_value=None)), \
         patch("citation_verify.verifier.doi_org.lookup", new=AsyncMock(return_value=None)):
        rec = await verifier.verify(CitationQuery(raw="???", hints={}))
        assert rec.status == "stub"


async def test_all_sources_miss_returns_missing_when_hints_present(verifier):
    with patch("citation_verify.verifier.pubmed.lookup", new=AsyncMock(return_value=None)), \
         patch("citation_verify.verifier.crossref.lookup", new=AsyncMock(return_value=None)), \
         patch("citation_verify.verifier.nap.lookup", new=AsyncMock(return_value=None)), \
         patch("citation_verify.verifier.bookshelf.lookup", new=AsyncMock(return_value=None)), \
         patch("citation_verify.verifier.doi_org.lookup", new=AsyncMock(return_value=None)):
        rec = await verifier.verify(CitationQuery(raw="Smith 2024 X", hints={"author": "Smith", "year": 2024}))
        assert rec.status == "missing"


async def test_metadata_mismatch_detected(verifier):
    canonical = _canonical(year=2024, pages="1488-1500")
    with patch("citation_verify.verifier.pubmed.lookup", new=AsyncMock(return_value=canonical)):
        q = CitationQuery(raw="PMID:38564681", hints={
            "pmid": "38564681", "year": 2023, "pages": "9999-9999",
        })
        rec = await verifier.verify(q)
        assert rec.status == "metadata_mismatch"
        assert rec.diff is not None


async def test_cache_hit_returns_without_network(verifier):
    canonical = _canonical()
    with patch("citation_verify.verifier.pubmed.lookup", new=AsyncMock(return_value=canonical)) as p:
        q = CitationQuery(raw="PMID:38564681", hints={"pmid": "38564681"})
        await verifier.verify(q)
        p.assert_awaited_once()
        rec = await verifier.verify(q)
        assert rec.cache_hit is True
        assert rec.source_of_truth == "cache"
        p.assert_awaited_once()  # not called again


async def test_prefer_corrigendum_does_not_pollute_default_lookup(verifier):
    original = _canonical(
        pmid="29394327",
        title="Association Between Addition of SGLT2 Inhibitors",
    )
    corrigendum = _canonical(
        pmid="30445524",
        title="Correction to: Association Between Addition of SGLT2 Inhibitors",
        publication_type=["Corrigendum"],
    )

    with patch(
        "citation_verify.verifier.pubmed.lookup",
        new=AsyncMock(side_effect=[corrigendum, original]),
    ) as p:
        prefer_q = CitationQuery(
            raw="PMID:30445524",
            hints={"pmid": "30445524"},
            prefer_corrigendum=True,
        )
        prefer_rec = await verifier.verify(prefer_q)
        assert prefer_rec.canonical.pmid == "30445524"

        default_q = CitationQuery(raw="PMID:30445524", hints={"pmid": "30445524"})
        default_rec = await verifier.verify(default_q)
        assert default_rec.cache_hit is False
        assert default_rec.canonical.pmid == "29394327"
        assert p.await_count == 2


async def test_default_lookup_swaps_even_after_prefer_corrigendum_cached(verifier):
    original = _canonical(pmid="29394327")
    corrigendum = _canonical(
        pmid="30445524",
        publication_type=["Corrigendum"],
    )

    with patch(
        "citation_verify.verifier.pubmed.lookup",
        new=AsyncMock(side_effect=[corrigendum, original]),
    ):
        await verifier.verify(CitationQuery(
            raw="PMID:30445524",
            hints={"pmid": "30445524"},
            prefer_corrigendum=True,
        ))
        default_rec = await verifier.verify(CitationQuery(
            raw="PMID:30445524",
            hints={"pmid": "30445524"},
        ))

    assert default_rec.canonical.pmid == "29394327"
    cached_default = await verifier.verify(CitationQuery(
        raw="PMID:30445524",
        hints={"pmid": "30445524"},
    ))
    assert cached_default.cache_hit is True
    assert cached_default.canonical.pmid == "29394327"


async def test_query_resolutions_routes_corrigendum_query_to_original(verifier):
    original = _canonical(pmid="29394327")

    with patch(
        "citation_verify.verifier.pubmed.lookup",
        new=AsyncMock(return_value=original),
    ) as p:
        first = await verifier.verify(CitationQuery(
            raw="PMID:30445524",
            hints={"pmid": "30445524"},
        ))
        assert first.canonical.pmid == "29394327"
        p.assert_awaited_once()

    cached = await verifier.verify(CitationQuery(
        raw="PMID:30445524",
        hints={"pmid": "30445524"},
    ))
    assert cached.cache_hit is True
    assert cached.canonical.pmid == "29394327"


async def test_legacy_corrigendum_cache_row_does_not_block_default_swap(verifier):
    await verifier._init_cache()
    stale_corrigendum = VerificationRecord(
        query=CitationQuery(raw="PMID:30445524", hints={"pmid": "30445524"}),
        status="verified",
        canonical=_canonical(
            pmid="30445524",
            publication_type=["Journal Article", "Published Erratum"],
        ),
        source_of_truth="pubmed",
        confidence="high",
        warnings=[],
        diff=None,
        cache_hit=False,
        fetched_at=datetime.now(UTC),
    )
    await verifier.cache.write(stale_corrigendum)

    with patch(
        "citation_verify.verifier.pubmed.lookup",
        new=AsyncMock(return_value=_canonical(pmid="29394327")),
    ) as p:
        rec = await verifier.verify(CitationQuery(
            raw="PMID:30445524",
            hints={"pmid": "30445524"},
        ))

    assert rec.cache_hit is False
    assert rec.canonical.pmid == "29394327"
    p.assert_awaited_once()
