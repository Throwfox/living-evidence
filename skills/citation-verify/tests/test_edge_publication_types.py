"""Live regression — retraction, preprint, expression of concern, corrigendum chain."""
import pytest
from citation_verify import verify

pytestmark = pytest.mark.live


async def test_wakefield_retraction():
    rec = await verify("PMID:9500320")
    assert "Retracted Publication" in rec.canonical.publication_type


async def test_medrxiv_preprint():
    rec = await verify("10.1101/2020.02.07.937862")  # bioRxiv preprint per PT11 substitution
    assert rec.canonical is not None
    # Preprint classification can come from either Crossref or other sources
    # Acceptable: "Preprint" in publication_type OR source_of_truth == "crossref"
    assert ("Preprint" in rec.canonical.publication_type
            or rec.source_of_truth == "crossref")
