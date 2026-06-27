"""P1.5 exit criterion: publication-primary model.

Proves end-to-end (FAKE inputs, no network):
  - publications are the only study nodes; NCT is never a study identifier
  - preprint+journal lineage still merges to one node
  - preprint-server DOIs are classified preprint at the record level
  - trials live in trials/ and cross-link to the studies that report them
"""
from living_evidence.tools.sources.records import SourceRecord, TrialRecord
from living_evidence.tools.sources.venue import classify_venue
from living_evidence.tools.digest.gate import FakeGate
from living_evidence.tools.pipeline.find_digest import run_find_digest
from living_evidence.tools.schema.mdio import read_md
from living_evidence.tools.schema.validator import validate_file

# preprint + its journal version (same DOI) -> one study; the journal version
# declares the trial it reports (NCT04000001 via DataBank metadata)
SLICE = [
    SourceRecord(source="pubmed", venue_type="preprint",
                 doi="10.1101/2023.01.01", title="GLP-1 RA and incident colorectal cancer",
                 year=2023, abstract="Preprint: incident CRC in T2D."),
    SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                 pmid="40000001", doi="10.1101/2023.01.01",
                 title="GLP-1 RA and incident colorectal cancer", year=2024,
                 abstract="Journal: incident CRC in T2D.", nct_refs=["NCT04000001"]),
]
TRIALS = [
    TrialRecord(nct="NCT04000001", title="Semaglutide in cancer patients",
                status="COMPLETED", start_year=2021, result_pmids=["40000001"]),
    TrialRecord(nct="NCT09999999", title="Unpublished GLP-1 trial",
                status="RECRUITING", start_year=2025),  # surveillance-only, no pub
]


def test_p1_5_exit_publication_primary(tmp_path):
    gate = FakeGate({"pmid:40000001": {"status": "verified"}})
    result = run_find_digest(SLICE, TRIALS, gate=gate, store_dir=tmp_path)

    # one publication study (preprint+journal merged); two trials in surveillance
    assert result["total"] == 1
    assert result["accepted"] == 1
    assert result["queued"] == 0
    assert result["trials"] == 2

    study = read_md(next((tmp_path / "studies").glob("s_*.json")))
    # publication-primary: NCT is never a study identifier
    assert "nct" not in study.identifiers
    assert study.identifiers["doi"] == "10.1101/2023.01.01"
    assert study.identifiers["pmid"] == "40000001"
    # lineage preserved on one node
    assert len(study.sources) == 2
    assert study.verification.status == "verified"
    # cross-link: the trial it reports, upgraded to reports_results
    assert any(r.nct == "NCT04000001" and r.relation == "reports_results"
               for r in study.trials)
    assert validate_file(next((tmp_path / "studies").glob("s_*.json"))) == []

    # trials/ surveillance track holds both, including the unpublished one
    trial_files = sorted((tmp_path / "trials").glob("t_*.json"))
    assert len(trial_files) == 2
    published = read_md(tmp_path / "trials" / "t_NCT04000001.json")
    assert study.study_id in published.studies
    unpublished = read_md(tmp_path / "trials" / "t_NCT09999999.json")
    assert unpublished.studies == []   # watched, no publication yet
    assert validate_file(tmp_path / "trials" / "t_NCT09999999.json") == []


def test_preprint_doi_classified_at_record_level():
    assert classify_venue("10.1101/2023.01.01") == "preprint"
