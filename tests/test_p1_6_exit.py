"""P1.6 exit criterion: FIND-stage relevance judge.

Proves end-to-end (FAKE judge + FAKE gate, no network):
  - an off-topic hit is judged irrelevant and routed to _rejected/, never gated
  - an on-topic hit is judged relevant, gated, and stamped with its verdict
  - counts reported: accepted / rejected / queued / total
"""
from living_evidence.tools.sources.records import SourceRecord
from living_evidence.tools.digest.gate import FakeGate
from living_evidence.tools.find.relevance import FakeJudge
from living_evidence.tools.schema.models import Relevance
from living_evidence.tools.pipeline.find_digest import run_find_digest
from living_evidence.tools.schema.mdio import read_md
from living_evidence.tools.schema.validator import validate_file

SLICE = [
    SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                 pmid="40000001", doi="10.1/onc", year=2024,
                 title="GLP-1 RA and incident colorectal cancer",
                 abstract="Incident CRC in T2D on GLP-1 RA."),
    SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                 pmid="40000002", doi="10.1/milk", year=2024,
                 title="Milk fat globule membrane and metabolic endotoxemia",
                 abstract="A dairy nutrition trial unrelated to GLP-1 or cancer."),
]


def test_p1_6_exit_relevance_filter(tmp_path):
    gate = FakeGate({
        "pmid:40000001": {"status": "verified"},
        "pmid:40000002": {"status": "verified"},  # would pass gate, but never reaches it
    })
    judge = FakeJudge({
        "GLP-1 RA and incident colorectal cancer":
            Relevance(relevant=True, confidence=0.95, reason="GLP-1 + cancer",
                      judged_against="GLP-1 RA AND cancer"),
        "Milk fat globule membrane and metabolic endotoxemia":
            Relevance(relevant=False, confidence=0.9, reason="dairy, off-topic",
                      judged_against="GLP-1 RA AND cancer"),
    })
    result = run_find_digest(SLICE, [], gate=gate, store_dir=tmp_path,
                             judge=judge, query="glp-1 cancer", scope="GLP-1 RA AND cancer")

    assert result["total"] == 2
    assert result["accepted"] == 1
    assert result["rejected"] == 1
    assert result["queued"] == 0

    accepted = read_md(next((tmp_path / "studies").glob("s_*.json")))
    assert accepted.relevance.relevant is True
    assert accepted.verification.status == "verified"
    assert validate_file(next((tmp_path / "studies").glob("s_*.json"))) == []

    rejected = read_md(next((tmp_path / "_rejected").glob("s_*.json")))
    assert rejected.relevance.relevant is False
    assert rejected.relevance.reason == "dairy, off-topic"
    assert rejected.verification is None
    assert validate_file(next((tmp_path / "_rejected").glob("s_*.json"))) == []
