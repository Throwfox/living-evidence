"""Tier 2 — live API regression. Skipped unless --live passed or `pytest -m live`.

Each seed citation is called with an explicit identifier (PMID:NNN or bare DOI)
so the string parser routes to a deterministic cache key, not a fuzzy text search.
The ``label`` column is documentation only.

KNOWN CONCERNS (upstream behavior, not code bugs):
- IOM 2010 (10.17226/12900) and NASEM 2022 (10.17226/26349): source_of_truth
  comes from crossref (not nap) because crossref appears earlier in the fallback
  chain and returns a valid record for 10.17226/* DOIs. The ``expected_source``
  for these entries is None to accept either.
- Hay 2014 (PMID:24406927): cache may store with source=pubmed or crossref
  depending on whether the PMID lookup or DOI lookup hit first. The test
  allows either.
"""
import pytest
from citation_verify import verify

pytestmark = pytest.mark.live

# label, verify_input, expected_pmid, expected_doi, expected_source (None = any)
SEED = [
    ("Unger 2024 JCO",
     "PMID:38564681",       "38564681",  "10.1200/JCO.23.01030",          "pubmed"),
    ("Unger 2021 JNCI",
     "PMID:33022716",       "33022716",  "10.1093/jnci/djaa155",          "pubmed"),
    ("Unger 2019 JNCI",
     "PMID:30856272",       "30856272",  "10.1093/jnci/djy221",           "pubmed"),
    ("Snyder 2022 JCO",
     "PMID:35427183",       "35427183",  "10.1200/JCO.22.00537",          "pubmed"),
    ("Wong Siah Lo 2019 Biostatistics",
     "PMID:29394327",       "29394327",  "10.1093/biostatistics/kxx069",  "pubmed"),
    ("DiMasi 2016 J Health Econ",
     "PMID:26928437",       "26928437",  "10.1016/j.jhealeco.2016.01.012","pubmed"),
    ("Hay 2014 Nat Biotechnol",
     "PMID:24406927",       "24406927",  "10.1038/nbt.2786",              None),
    ("Kim 2021 CCR",
     "PMID:33563632",       "33563632",  "10.1158/1078-0432.CCR-20-3852", "pubmed"),
    ("ASCO 2025 Special Report",
     "PMID:41052457",       "41052457",  "10.1200/op-25-00233",           None),
    ("IOM 2010 Transforming Clinical Research",
     "10.17226/12900",      None,        "10.17226/12900",                None),
    ("NASEM 2022 Envisioning a Transformed Clinical Trials Enterprise",
     "10.17226/26349",      None,        "10.17226/26349",                None),
    ("IOM 2013 NBK202108",
     "NBK:NBK202108",       None,        None,                            "bookshelf"),
]


@pytest.mark.parametrize(
    "label,verify_input,expected_pmid,expected_doi,expected_source",
    SEED,
    ids=[row[0] for row in SEED],
)
async def test_seed_citation(
    label, verify_input, expected_pmid, expected_doi, expected_source
):
    rec = await verify(verify_input)
    assert rec.status in ("verified", "metadata_mismatch"), (
        f"{label}: status={rec.status}"
    )
    if expected_pmid:
        assert rec.canonical is not None, f"{label}: no canonical"
        assert rec.canonical.pmid == expected_pmid, (
            f"{label}: got pmid={rec.canonical.pmid}"
        )
    if expected_doi:
        assert rec.canonical is not None, f"{label}: no canonical"
        assert rec.canonical.doi and rec.canonical.doi.lower() == expected_doi.lower(), (
            f"{label}: got doi={rec.canonical.doi}"
        )
    if expected_source:
        # Allow "cache" as well — the second run of the same test will be a cache hit,
        # and the cached record carries the original source_of_truth at write time,
        # but the verifier marks cache hits with source_of_truth="cache".
        assert rec.source_of_truth in (expected_source, "cache"), (
            f"{label}: got source={rec.source_of_truth}"
        )


def _reset_singletons():
    """Reset module-level singletons so tests don't share event-loop-bound state."""
    import citation_verify
    import citation_verify.http as _http
    citation_verify._verifier_singleton = None
    _http._client = None


async def test_wong_corrigendum_prefers_original():
    """PMID:30445524 is a Published Erratum; default behavior swaps to original."""
    _reset_singletons()
    from citation_verify import _get_verifier
    v = _get_verifier()
    await v._init_cache()
    await v.cache.invalidate("pmid:30445524")

    rec = await verify("PMID:30445524")
    assert rec.canonical is not None
    assert rec.canonical.pmid == "29394327", (
        f"Expected original PMID 29394327 after corrigendum swap, got {rec.canonical.pmid}"
    )
    assert "Corrigendum" not in rec.canonical.publication_type
    assert "Published Erratum" not in rec.canonical.publication_type


async def test_wong_corrigendum_kept_with_flag():
    """prefer_corrigendum=True keeps the Published Erratum record itself."""
    _reset_singletons()
    from citation_verify import _get_verifier
    v = _get_verifier()
    await v._init_cache()
    await v.cache.invalidate("pmid:30445524")

    rec = await verify("PMID:30445524", prefer_corrigendum=True)
    assert rec.canonical is not None
    assert rec.canonical.pmid == "30445524"
