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
    assert [e["i"] for e in extract_events if e["i"] > 0] == [1, 2]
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
