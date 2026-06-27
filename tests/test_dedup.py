from living_evidence.tools.sources.records import SourceRecord
from living_evidence.tools.sources.dedup import dedup_to_studies
from living_evidence.tools.schema.models import Study, LifecycleStatus


def test_shared_doi_merges_into_one_study():
    recs = [
        SourceRecord(source="pubmed", venue_type="preprint",
                     doi="10.1/x", title="A", year=2023),
        SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                     pmid="1", doi="10.1/X", title="A", year=2024),  # same DOI, diff case
    ]
    studies = dedup_to_studies(recs)
    assert len(studies) == 1
    s = studies[0]
    assert isinstance(s, Study)
    assert s.study_id.startswith("s_")
    assert s.identifiers.get("doi") == "10.1/x"
    assert s.identifiers.get("pmid") == "1"
    assert "nct" not in s.identifiers          # NCT is never a study identifier now
    assert len(s.sources) == 2
    assert s.lifecycle_status == LifecycleStatus.found
    assert s.venue_type == "peer-reviewed-journal"  # highest tier wins


def test_distinct_records_stay_separate():
    recs = [
        SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                     pmid="1", doi="10.1/a", title="A", year=2024),
        SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                     pmid="2", doi="10.1/b", title="B", year=2024),
    ]
    studies = dedup_to_studies(recs)
    assert len(studies) == 2


def test_shared_title_year_merges():
    recs = [
        SourceRecord(source="pubmed", venue_type="preprint",
                     doi="10.1/pp", title="Same Title", year=2023),
        SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                     pmid="9", title="same   title", year=2023),  # whitespace/case differ
    ]
    studies = dedup_to_studies(recs)
    assert len(studies) == 1
    assert studies[0].venue_type == "peer-reviewed-journal"
    # each manifestation keeps its own source + venue_type (lineage preserved)
    members = studies[0].sources
    assert {m.venue_type for m in members} == {"preprint", "peer-reviewed-journal"}
    assert all(m.source == "pubmed" for m in members)


def test_study_id_is_deterministic():
    recs = [SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                         pmid="1", doi="10.1/x", title="A", year=2024)]
    a = dedup_to_studies(recs)[0].study_id
    b = dedup_to_studies(recs)[0].study_id
    assert a == b


def test_keyless_record_has_deterministic_study_id():
    # title but no year -> no doi/nct/title+year key
    recs = [SourceRecord(source="pubmed", venue_type="preprint", title="No Year Here")]
    a = dedup_to_studies(recs)
    b = dedup_to_studies([SourceRecord(source="pubmed", venue_type="preprint", title="No Year Here")])
    assert len(a) == 1 and len(b) == 1
    assert a[0].study_id == b[0].study_id          # stable across separate calls / instances
    assert a[0].study_id.startswith("s_")


def test_two_distinct_keyless_records_do_not_collapse():
    recs = [
        SourceRecord(source="pubmed", venue_type="preprint", title="Alpha", raw_id="A"),
        SourceRecord(source="pubmed", venue_type="preprint", title="Beta", raw_id="B"),
    ]
    studies = dedup_to_studies(recs)
    assert len({s.study_id for s in studies}) == 2   # distinct ids, no accidental merge


def test_same_pmid_merges_even_without_doi():
    recs = [
        SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                     pmid="7", title="One Title", year=2024),
        SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                     pmid="7", title="Slightly Different Title", year=2025),
    ]
    studies = dedup_to_studies(recs)
    assert len(studies) == 1
    assert studies[0].identifiers["pmid"] == "7"


def test_nct_refs_become_trial_refs_on_study():
    recs = [
        SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                     pmid="1", doi="10.1/x", title="A", year=2024,
                     nct_refs=["NCT222", "NCT111"]),
    ]
    s = dedup_to_studies(recs)[0]
    assert {r.nct for r in s.trials} == {"NCT111", "NCT222"}
    assert all(r.relation == "declared_by_pub" for r in s.trials)
