from living_evidence.tools.pipeline.refresh import run_refresh
from living_evidence.tools.state.io import state_path, load_state, save_state
from living_evidence.tools.state.ledger import new_state


def _init_state(tmp_path):
    st = new_state(str(tmp_path), now="2026-06-20T00:00:00+00:00", query="q")
    save_state(st, tmp_path)


def test_run_refresh_emits_stage_frames(tmp_path):
    _init_state(tmp_path)
    events = []
    tail = [("extract", lambda: {"ok": 1}, True),
            ("dashboard", lambda: {"ok": 2}, False)]
    run_refresh(tmp_path, now="2026-06-20T00:00:00+00:00",
                find_fn=lambda mindate: {"accepted": 0},
                tail_stages=tail, on_progress=events.append)
    refresh = [e for e in events if e["phase"] == "refresh"]
    assert [(e["i"], e["item"]) for e in refresh] == [
        (1, "find"), (2, "extract"), (3, "dashboard")]
    assert all(e["n"] == 3 for e in refresh)


def test_run_refresh_default_noop(tmp_path):
    _init_state(tmp_path)
    out = run_refresh(tmp_path, now="2026-06-20T00:00:00+00:00",
                      find_fn=lambda mindate: {"accepted": 0}, tail_stages=[])
    assert "stages" in out and out["stages"]["find"] == {"accepted": 0}
