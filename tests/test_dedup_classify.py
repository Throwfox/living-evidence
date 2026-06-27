"""Tests: dedup_to_studies wires classify_study → study_class/study_design/design_code."""
from living_evidence.tools.sources.records import SourceRecord
from living_evidence.tools.sources.dedup import dedup_to_studies


def test_digest_sets_ontology_fields_from_pubtypes():
    studies = dedup_to_studies([
        SourceRecord(
            source="pubmed",
            venue_type="peer-reviewed-journal",
            pmid="1",
            title="A case of X",
            year=2026,
            pub_types=["Case Reports", "Journal Article"],
        )
    ])
    s = studies[0]
    assert (s.study_class, s.study_design, s.design_code) == (
        "observational", "case_report", "C15362"
    )


def test_digest_leaves_ontology_none_for_bare_journal_article():
    studies = dedup_to_studies([
        SourceRecord(
            source="pubmed",
            venue_type="peer-reviewed-journal",
            pmid="2",
            title="A cohort study",
            year=2026,
            pub_types=["Journal Article"],
        )
    ])
    s = studies[0]
    assert s.study_class is None
    assert s.study_design is None
    assert s.design_code is None
