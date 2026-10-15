import json
from pathlib import Path
from living_evidence.tools.progress import make_emitter, finalize_progress, _noop

FIXED = "2026-06-20T12:00:00+00:00"
def _clock():
    return FIXED


def test_emitter_writes_frame(tmp_path, capsys):
    emit = make_emitter(tmp_path, now=_clock)
    emit({"phase": "extract", "i": 3, "n": 11, "item": "s_x"})
    frame = json.loads((tmp_path / ".progress.json").read_text(encoding="utf-8"))
    assert frame["phase"] == "extract" and frame["i"] == 3 and frame["n"] == 11
    assert frame["item"] == "s_x" and frame["pct"] == 27
    assert frame["done"] is False and frame["updated"] == FIXED
    assert capsys.readouterr().err.strip() == "extract: 3/11 — s_x"


def test_recent_ring_caps_at_8(tmp_path):
    emit = make_emitter(tmp_path, now=_clock, quiet=True)
    for k in range(1, 11):
        emit({"phase": "normalize", "i": k, "n": 10})
    frame = json.loads((tmp_path / ".progress.json").read_text(encoding="utf-8"))
    assert len(frame["recent"]) == 8
    assert frame["recent"][-1] == "normalize: 10/10"


def test_quiet_suppresses_stderr_but_writes_file(tmp_path, capsys):
    emit = make_emitter(tmp_path, now=_clock, quiet=True)
    emit({"phase": "fidelity", "i": 1, "n": 2, "item": "s_y"})
    assert capsys.readouterr().err == ""
    assert (tmp_path / ".progress.json").exists()


def test_emitter_swallows_write_error(tmp_path):
    # store_dir is a FILE, so writing <file>/.progress.json fails — must not raise
    f = tmp_path / "not-a-dir"
    f.write_text("x")
    emit = make_emitter(f, now=_clock)
    emit({"phase": "extract", "i": 1, "n": 1})   # no exception


def test_pct_none_when_n_zero(tmp_path):
    emit = make_emitter(tmp_path, now=_clock, quiet=True)
    emit({"phase": "extract", "i": 0, "n": 0})
    assert json.loads((tmp_path / ".progress.json").read_text(encoding="utf-8"))["pct"] is None


def test_finalize_writes_done(tmp_path):
    finalize_progress(tmp_path, "extract", now=_clock)
    frame = json.loads((tmp_path / ".progress.json").read_text(encoding="utf-8"))
    assert frame["done"] is True and frame["phase"] == "extract" and frame["updated"] == FIXED


def test_noop_returns_none():
    assert _noop({"phase": "x"}) is None


def test_emitter_passes_stage_and_sub_progress_through(tmp_path):
    """Long items (one paper = many LLM calls) need a second, inner counter so
    a UI can show the run is alive between outer ticks."""
    emit = make_emitter(tmp_path, quiet=True, now=_clock)
    emit({"phase": "extract", "i": 1, "n": 2, "item": "s_x", "stage": "verify",
          "sub_i": 3, "sub_n": 10, "detail": "claim 3/10"})
    frame = json.loads((tmp_path / ".progress.json").read_text(encoding="utf-8"))
    assert frame["stage"] == "verify"
    assert frame["sub_i"] == 3 and frame["sub_n"] == 10
    assert frame["sub_pct"] == 30
    assert frame["pct"] == 50


def test_emitter_sub_fields_absent_by_default(tmp_path):
    emit = make_emitter(tmp_path, quiet=True, now=_clock)
    emit({"phase": "extract", "i": 1, "n": 2})
    frame = json.loads((tmp_path / ".progress.json").read_text(encoding="utf-8"))
    assert frame["stage"] is None and frame["sub_i"] is None and frame["sub_pct"] is None


def test_emitter_accumulates_per_item_outcomes(tmp_path):
    """Outcomes ride in the heartbeat so a UI can update per-item status
    without reading files the run is writing (Windows locks on replace)."""
    emit = make_emitter(tmp_path, quiet=True, now=_clock)
    emit({"phase": "extract", "i": 1, "n": 2, "item": "s_a", "outcome": "extracted"})
    emit({"phase": "extract", "i": 2, "n": 2, "item": "s_b", "stage": "fulltext"})
    emit({"phase": "extract", "i": 2, "n": 2, "item": "s_b", "outcome": "needs_fulltext"})
    frame = json.loads((tmp_path / ".progress.json").read_text(encoding="utf-8"))
    assert frame["outcomes"] == {"s_a": "extracted", "s_b": "needs_fulltext"}
