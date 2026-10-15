"""Per-study Extract status: what still needs extracting, what is done, and
what is blocked on full text -- the table the web Extract page renders."""
import json

from living_evidence.tools.pipeline.extract_run import run_extract
from living_evidence.tools.pipeline.extract_status import extract_status
from living_evidence.tools.extract.extractor import FakeExtractor
from living_evidence.tools.schema.mdio import write_md
from living_evidence.tools.schema.models import Study, VenueType

_DRAFT = {
    "population": {"label": "adults", "quote": "adults", "confidence": 0.9},
    "intervention": {"label": "semaglutide", "quote": "sema", "confidence": 0.9},
    "outcome": {"label": "CRC incidence", "quote": "CRC", "confidence": 0.9},
    "finding": {"effect": "HR", "value": 0.82, "ci": [0.71, 0.95], "quote": "HR 0.82"},
    "_review": [],
}


def _study(store, sid, title):
    write_md(Study(study_id=sid, venue_type=VenueType.peer_reviewed_journal,
                   identifiers={"pmid": sid[-7:]}, title=title, study_type="primary"),
             store / "studies" / f"{sid}.json", body="abstract")


def _store(tmp_path):
    (tmp_path / "studies").mkdir()
    (tmp_path / "fulltext").mkdir()
    return tmp_path


def _by_id(status):
    return {row["study_id"]: row for row in status["rows"]}


def test_never_run_study_is_pending(tmp_path):
    store = _store(tmp_path)
    _study(store, "s_aaa1111111", "A")
    status = extract_status(store)
    assert _by_id(status)["s_aaa1111111"]["status"] == "pending"
    assert status["counts"]["pending"] == 1 and status["counts"]["total"] == 1


def test_local_full_text_not_yet_extracted_is_ready(tmp_path):
    store = _store(tmp_path)
    _study(store, "s_bbb2222222", "B")
    (store / "fulltext" / "s_bbb2222222.txt").write_text("Full text HR 0.82 CRC.")
    row = _by_id(extract_status(store))["s_bbb2222222"]
    assert row["status"] == "fulltext_ready" and row["has_fulltext"] is True


def test_extracted_and_needs_fulltext_after_a_run(tmp_path):
    store = _store(tmp_path)
    _study(store, "s_ccc3333333", "C has text")
    _study(store, "s_ddd4444444", "D no text")
    (store / "fulltext" / "s_ccc3333333.txt").write_text("Full text HR 0.82 CRC.")
    run_extract(store, FakeExtractor([_DRAFT]), scope="x", fetch=None)

    status = extract_status(store)
    rows = _by_id(status)
    assert rows["s_ccc3333333"]["status"] == "extracted"
    assert rows["s_ccc3333333"]["claims"] == 1
    assert rows["s_ddd4444444"]["status"] == "needs_fulltext"
    assert status["counts"]["extracted"] == 1 and status["counts"]["needs_fulltext"] == 1
    assert status["last_run_id"]


def test_uploaded_pdf_turns_needs_fulltext_into_ready(tmp_path):
    store = _store(tmp_path)
    _study(store, "s_eee5555555", "E")
    run_extract(store, FakeExtractor([_DRAFT]), scope="x", fetch=None)
    assert _by_id(extract_status(store))["s_eee5555555"]["status"] == "needs_fulltext"
    (store / "fulltext" / "s_eee5555555.txt").write_text("Full text HR 0.82 CRC.")
    assert _by_id(extract_status(store))["s_eee5555555"]["status"] == "fulltext_ready"


def test_transient_fulltext_failure_is_reported_separately(tmp_path):
    store = _store(tmp_path)
    _study(store, "s_fff6666666", "F")
    run_dir = store / "_audit" / "runs" / "extract-20260101T000000Z-aaaaaaaa"
    run_dir.mkdir(parents=True)
    (run_dir / "result.json").write_text(json.dumps({
        "run_id": "extract-20260101T000000Z-aaaaaaaa", "needs_fulltext": [],
        "fulltext_errors": [{"study_id": "s_fff6666666"}]}), encoding="utf-8")
    assert _by_id(extract_status(store))["s_fff6666666"]["status"] == "fulltext_error"


def test_unfinished_run_without_result_is_ignored(tmp_path):
    """A run killed mid-way (no result.json) must not mask the last finished one."""
    store = _store(tmp_path)
    _study(store, "s_ggg7777777", "G")
    run_extract(store, FakeExtractor([_DRAFT]), scope="x", fetch=None)
    (store / "_audit" / "runs" / "extract-29991231T000000Z-zzzzzzzz").mkdir(parents=True)
    assert _by_id(extract_status(store))["s_ggg7777777"]["status"] == "needs_fulltext"


def test_current_study_is_marked_in_progress(tmp_path):
    store = _store(tmp_path)
    _study(store, "s_hhh8888888", "H")
    status = extract_status(store, current_study_id="s_hhh8888888")
    assert _by_id(status)["s_hhh8888888"]["status"] == "in_progress"
    assert status["counts"]["in_progress"] == 1


def test_empty_store(tmp_path):
    status = extract_status(tmp_path)
    assert status["rows"] == [] and status["counts"]["total"] == 0
