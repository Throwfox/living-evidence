"""_abstract_for picks the abstract the relevance judge sees for a deduped study."""
from living_evidence.tools.pipeline.find_digest import _abstract_for
from living_evidence.tools.sources.dedup import dedup_to_studies
from living_evidence.tools.sources.records import SourceRecord


def test_abstract_for_skips_member_records_without_an_abstract():
    # A WoS hit (Starter API: no abstract) listed before its PubMed twin must not
    # hide the PubMed abstract from the judge.
    records = [
        SourceRecord(source="wos", venue_type="peer-reviewed-journal", pmid="111", title="T",
                     abstract=None, raw_id="WOS:1"),
        SourceRecord(source="pubmed", venue_type="peer-reviewed-journal", pmid="111", title="T",
                     abstract="The real abstract.", raw_id="111"),
    ]
    [study] = dedup_to_studies(records)
    assert _abstract_for(study, records) == "The real abstract."
