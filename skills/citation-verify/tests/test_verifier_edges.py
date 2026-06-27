from datetime import datetime, UTC
from unittest.mock import AsyncMock, patch

import asyncio

from citation_verify.models import CitationQuery, VerificationRecord
from citation_verify.verifier import Verifier


async def test_awaiter_fall_through_when_outcome_cleaned_up(tmp_path):
    verifier = Verifier(cache_dir=tmp_path)
    await verifier._init_cache()
    query = CitationQuery(raw="PMID:99999999", hints={"pmid": "99999999"})
    key = "pmid:99999999"
    event = asyncio.Event()
    event.set()
    verifier._inflight[key] = event

    missing = VerificationRecord(
        query=query,
        status="missing",
        canonical=None,
        source_of_truth=None,
        confidence="low",
        warnings=[],
        diff=None,
        cache_hit=False,
        fetched_at=datetime.now(UTC),
    )

    with patch.object(verifier.cache, "read", new=AsyncMock(return_value=None)), \
         patch.object(verifier.cache, "read_by_query", new=AsyncMock(return_value=None)), \
         patch.object(verifier, "_run_chain", new=AsyncMock(return_value=missing)) as rerun:
        rec = await verifier.verify(query)

    assert rec.status == "missing"
    rerun.assert_awaited_once_with(query)
