"""Task 2: verify per-item progress events from extract/normalize/fidelity runners."""
from pathlib import Path
from living_evidence.tools.pipeline.extract_run import run_extract
from living_evidence.tools.pipeline.normalize_run import run_normalize
from living_evidence.tools.fidelity.run import run_fidelity
from living_evidence.tools.extract.extractor import FakeExtractor
from living_evidence.tools.fidelity.judge import FakeFidelityJudge
from living_evidence.tools.normalize.normalizer import FakeNormalizer
from living_evidence.tools.schema.mdio import write_md, write_node
from living_evidence.tools.schema.models import Study, Claim, Facet, VenueType

_DRAFT = {
    "population": {"label": "adults", "quote": "adults", "confidence": 0.9},
    "intervention": {"label": "semaglutide", "quote": "sema", "confidence": 0.9},
    "outcome": {"label": "CRC incidence", "quote": "CRC", "confidence": 0.9},
    "finding": {"effect": "HR", "value": 0.82, "ci": [0.71, 0.95], "quote": "HR 0.82"},
    "_review": [],
}


def _study(store, sid, pmid):
    write_md(Study(study_id=sid, venue_type=VenueType.peer_reviewed_journal,
                   identifiers={"pmid": pmid}, title="t", study_type="primary"),
             store / "studies" / f"{sid}.json", body="abstract")


def test_run_extract_emits_per_study(tmp_path):
    (tmp_path / "studies").mkdir(); (tmp_path / "fulltext").mkdir()
    for sid in ("s_aaa1111111", "s_bbb2222222"):
        _study(tmp_path, sid, sid[-7:])
        (tmp_path / "fulltext" / f"{sid}.txt").write_text("Full text HR 0.82 CRC.")
    events = []
    run_extract(tmp_path, FakeExtractor([_DRAFT, _DRAFT]), scope="x", fetch=None,
                on_progress=events.append)
    extract_events = [e for e in events if e["phase"] == "extract"]
    assert extract_events[0]["i"] == 0 and extract_events[0]["n"] == 2     # initial
    # several stage events per study (fulltext/extract/verify) share its index
    assert sorted({e["i"] for e in extract_events if e["i"] > 0}) == [1, 2]
    assert [e["i"] for e in extract_events if e.get("stage") == "fulltext"
            and e["detail"] == "resolving full text"] == [1, 2]
    assert all(e["n"] == 2 for e in extract_events)


def test_run_extract_default_noop_still_runs(tmp_path):
    (tmp_path / "studies").mkdir(); (tmp_path / "fulltext").mkdir()
    _study(tmp_path, "s_ccc3333333", "3333333")
    (tmp_path / "fulltext" / "s_ccc3333333.txt").write_text("full text")
    r = run_extract(tmp_path, FakeExtractor([_DRAFT]), fetch=None)   # no on_progress
    assert r["studies_extracted"] == 1


def test_run_normalize_emits_bucketed_with_final(tmp_path):
    (tmp_path / "claims").mkdir()
    for k in range(5):
        write_node(Claim(claim_id=f"c_{k:08d}", study_id="s_1", frame="PICO",
                         intervention=Facet(label="x"), outcome=Facet(label="y"),
                         population=Facet(label="z")),
                   tmp_path / "claims" / f"c_{k:08d}.json")
    events = []
    run_normalize(tmp_path, FakeNormalizer(), vocab_root=tmp_path / "vocab",
                  on_progress=events.append)
    norm = [e for e in events if e["phase"] == "normalize"]
    assert norm and norm[-1]["i"] == 5 and norm[-1]["n"] == 5      # final frame at i==n


def test_run_fidelity_emits_per_study(tmp_path):
    (tmp_path / "studies").mkdir(); (tmp_path / "claims").mkdir()
    for sid in ("s_d1", "s_d2"):
        _study(tmp_path, sid, sid)
    events = []
    run_fidelity(tmp_path, FakeFidelityJudge(), now="2026-06-20T00:00:00+00:00",
                 on_progress=events.append)
    fid = [e for e in events if e["phase"] == "fidelity"]
    assert [e["i"] for e in fid] == [1, 2] and all(e["n"] == 2 for e in fid)


def test_run_extract_emits_stage_and_per_claim_verify_progress(tmp_path):
    from living_evidence.tools.extract.verifier import FakeVerifier
    (tmp_path / "studies").mkdir(); (tmp_path / "fulltext").mkdir()
    _study(tmp_path, "s_ddd4444444", "4444444")
    (tmp_path / "fulltext" / "s_ddd4444444.txt").write_text("Full text HR 0.82 CRC.")
    second = {**_DRAFT, "outcome": {"label": "HCC incidence", "quote": "CRC", "confidence": 0.9}}
    events = []
    run_extract(tmp_path, FakeExtractor([_DRAFT, second]), scope="x", fetch=None,
                verifier=FakeVerifier(), on_progress=events.append)
    stages = [e.get("stage") for e in events if e.get("stage")]
    assert stages.index("fulltext") < stages.index("extract") < stages.index("verify")
    verify = [e for e in events if e.get("stage") == "verify"]
    assert [e["sub_i"] for e in verify] == [1, 2]
    assert all(e["sub_n"] == 2 and e["i"] == 1 and e["n"] == 1 for e in verify)
    assert all(e["item"] == "s_ddd4444444" for e in verify)


class _ChunkReportingExtractor(FakeExtractor):
    """Extractor exposing the optional set_progress_callback hook."""

    def set_progress_callback(self, cb):
        self._cb = cb

    def extract(self, full_text, scope, title, study_type=None):
        self._cb({"chunk": 1, "chunks": 2, "step": "judge"})
        return super().extract(full_text, scope, title, study_type=study_type)


def test_run_extract_forwards_extractor_chunk_progress(tmp_path):
    (tmp_path / "studies").mkdir(); (tmp_path / "fulltext").mkdir()
    _study(tmp_path, "s_eee5555555", "5555555")
    (tmp_path / "fulltext" / "s_eee5555555.txt").write_text("Full text HR 0.82 CRC.")
    events = []
    run_extract(tmp_path, _ChunkReportingExtractor([_DRAFT]), scope="x", fetch=None,
                on_progress=events.append)
    chunk = [e for e in events if e.get("stage") == "extract" and e.get("sub_n")]
    assert chunk and chunk[0]["sub_i"] == 1 and chunk[0]["sub_n"] == 2
    assert chunk[0]["item"] == "s_eee5555555" and "judge" in chunk[0]["detail"]


def test_run_find_digest_emits_per_study_screen_progress(tmp_path):
    from living_evidence.tools.digest.gate import FakeGate
    from living_evidence.tools.pipeline.find_digest import run_find_digest
    from living_evidence.tools.sources.records import SourceRecord
    records = [SourceRecord(source="pubmed", venue_type="peer-reviewed-journal",
                            pmid=str(k), doi=f"10.1/{k}", title=f"Paper {k}", year=2024,
                            abstract="a") for k in (1, 2, 3)]
    events = []
    run_find_digest(records, [], gate=FakeGate({}), store_dir=tmp_path, query="q",
                    on_progress=events.append)
    screen = [e for e in events if e.get("stage") == "screen"]
    assert screen[0]["i"] == 0 and screen[0]["n"] == 3
    assert [e["i"] for e in screen if e["i"]] == [1, 2, 3]
    assert {e["item"] for e in screen if e["i"]} == {"Paper 1", "Paper 2", "Paper 3"}
    assert all(e["phase"] == "find" for e in screen)


def test_run_extract_reports_each_study_outcome(tmp_path):
    (tmp_path / "studies").mkdir(); (tmp_path / "fulltext").mkdir()
    _study(tmp_path, "s_fff6666666", "6666666")
    _study(tmp_path, "s_ggg7777777", "7777777")
    (tmp_path / "fulltext" / "s_fff6666666.txt").write_text("Full text HR 0.82 CRC.")
    events = []
    run_extract(tmp_path, FakeExtractor([_DRAFT]), scope="x", fetch=None, on_progress=events.append)
    outcomes = {e["item"]: e["outcome"] for e in events if e.get("outcome")}
    assert outcomes == {"s_fff6666666": "extracted", "s_ggg7777777": "needs_fulltext"}

    events.clear()  # second pass: the extracted study is skipped as already current
    run_extract(tmp_path, FakeExtractor([_DRAFT]), scope="x", fetch=None, on_progress=events.append)
    assert {e["item"]: e["outcome"] for e in events if e.get("outcome")}["s_fff6666666"] == "extracted"
