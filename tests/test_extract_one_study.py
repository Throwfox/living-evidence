"""Extracting one study again: only that study, read afresh, with nothing else touched."""
import json

import pytest

from living_evidence.tools.extract.chunks import finish_redo, redo_started, start_redo
from living_evidence.tools.pipeline.extract_plan import plan_extract
from living_evidence.tools.pipeline.extract_run import run_extract
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Study, VenueType
from living_evidence.tools.state.ledger import PhaseState, PhaseStatus, new_state, record_extract

DRAFT = {"frame": "PICO", "population": {"label": "adults", "quote": "adults"},
         "intervention": {"label": "GLP-1 RA", "quote": "GLP-1 RA"},
         "comparator": {"label": "insulin", "quote": "insulin"},
         "outcome": {"label": "cancer", "quote": "cancer"},
         "finding": {"effect": "HR", "value": 0.8, "ci": [0.7, 0.9], "quote": "HR 0.8 (0.7-0.9)"}}


class Extractor:
    def __init__(self):
        self.read = []

    def extraction_signature(self, scope, title, study_type=None):
        return "recipe"

    def set_checkpoint_context(self, directory, study_id):
        self.directory = directory

    def chunk_work(self, text, scope, title, study_type=None):
        cached = (self.directory / "ch_1.json").is_file()
        return [{"chunk_id": "ch_1", "chars": len(text), "cached": cached}]

    def extract(self, text, scope, title, study_type=None):
        self.read.append((title, (self.directory / "ch_1.json").is_file()))
        self.directory.mkdir(parents=True, exist_ok=True)
        (self.directory / "ch_1.json").write_text('{"status": "success"}', encoding="utf-8")
        return [json.loads(json.dumps(DRAFT))]


@pytest.fixture
def store(tmp_path):
    for name in ("studies", "claims", "fulltext"):
        (tmp_path / name).mkdir()
    for sid in ("s_1", "s_2"):
        write_node(Study(study_id=sid, venue_type=VenueType.peer_reviewed_journal, title=sid,
                         identifiers={"pmid": sid[-1]}, study_type="primary"),
                   tmp_path / "studies" / f"{sid}.json")
        (tmp_path / "fulltext" / f"{sid}.txt").write_text(
            "In adults GLP-1 RA against insulin gave cancer HR 0.8 (0.7-0.9).", encoding="utf-8")
    run_extract(tmp_path, Extractor(), look_online=False)
    return tmp_path


def test_one_study_is_planned_and_read_again_in_full(store):
    assert plan_extract(store, Extractor())["would_extract"] == []
    plan = plan_extract(store, Extractor(), study_ids=["s_2"])
    assert [e["study_id"] for e in plan["would_extract"]] == ["s_2"]
    assert plan["would_extract"][0]["chunks_cached"] == 0 and len(plan["chunk_chars"]) == 1
    extractor = Extractor()
    result = run_extract(store, extractor, look_online=False, study_ids=["s_2"])
    assert extractor.read == [("s_2", False)] and result["studies_extracted"] == 1
    kept = store / "_audit" / "chunk-checkpoints" / "s_2" / "replaced"
    assert len(list(kept.rglob("ch_1.json"))) == 1                # the earlier answers are kept
    assert len(read_node(store / "studies" / "s_1.json").claims) == 1


def test_an_unknown_study_is_refused(store):
    for call in (lambda: plan_extract(store, Extractor(), study_ids=["s_9"]),
                 lambda: run_extract(store, Extractor(), look_online=False, study_ids=["s_9"])):
        with pytest.raises(ValueError, match="s_9"):
            call()


def test_a_redo_that_stopped_part_way_continues_without_paying_twice(tmp_path):
    root = tmp_path / "s_1"
    root.mkdir()
    (root / "ch_old.json").write_text("{}", encoding="utf-8")
    assert start_redo(root, "run-1") == 1 and redo_started(root)
    (root / "ch_new.json").write_text("{}", encoding="utf-8")       # paid for, then stopped
    assert start_redo(root, "run-2") == 0 and (root / "ch_new.json").is_file()
    finish_redo(root)
    assert not redo_started(root) and start_redo(root, "run-3") == 1


def test_one_study_does_not_overwrite_the_projects_extraction_counts():
    state = new_state("x", now="2026-12-26T00:00:00+00:00")
    state.phases["extract"] = PhaseState(status=PhaseStatus.done, counts={"claims": 4000},
                                         last_run="2026-12-26T00:00:00+00:00")
    record_extract(state, {"studies_extracted": 1, "claims": 3}, now="2026-12-27T00:00:00+00:00",
                   one_study=True)
    assert state.phases["extract"].counts == {"claims": 4000}
    assert state.lineage[-1].kind == "extract"


def test_the_saved_summary_of_the_paper_is_written_and_priced_again_too(store):
    class WithCard(Extractor):
        study_context = True

        def context_work(self, text, title):
            return {"chars": len(text), "cached": (self.directory / "_study_context.json").is_file()}

    root = store / "_audit" / "chunk-checkpoints" / "s_2"
    (root / "_study_context.json").write_text("{}", encoding="utf-8")
    assert len(plan_extract(store, WithCard(), study_ids=["s_2"])["context_chars"]) == 1
    run_extract(store, WithCard(), look_online=False, study_ids=["s_2"])
    assert not (root / "_study_context.json").exists()
    assert len(list((root / "replaced").rglob("_study_context.json"))) == 1
