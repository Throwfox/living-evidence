from living_evidence.tools.pipeline.refresh import run_refresh
from living_evidence.tools.state.ledger import new_state
from living_evidence.tools.state.io import save_state, load_state

NOW = "2026-06-19T12:00:00Z"


def _store(tmp_path, watermark=None):
    st = new_state(str(tmp_path), now="2026-06-01T00:00:00Z")
    if watermark:
        st.watermarks["pubmed"] = watermark
    save_state(st, str(tmp_path))
    return tmp_path


def test_refresh_runs_stages_in_order_and_advances_watermark(tmp_path):
    _store(tmp_path, watermark="2026-05-01")
    order = []
    seen_mindate = {}

    def find_fn(md):
        seen_mindate["md"] = md
        order.append("find")
        return {"accepted": 2}

    tail = [
        ("extract", lambda: (order.append("extract"), {"studies_extracted": 1})[1], True),
        ("mismatch", lambda: (order.append("mismatch"), {"clusters": 3})[1], False),
    ]
    res = run_refresh(tmp_path, now=NOW, find_fn=find_fn, tail_stages=tail)
    assert order == ["find", "extract", "mismatch"]
    assert seen_mindate["md"] == "2026-05-01"           # used the stored watermark
    assert res["stages"]["find"]["accepted"] == 2
    assert res["watermark"]["pubmed"] == "2026-06-19"   # advanced to now's date
    assert load_state(str(tmp_path)).watermarks["pubmed"] == "2026-06-19"


def test_refresh_preserves_find_phase_write(tmp_path):
    # find_fn writes a phase to state (as the real CLI closure does); run_refresh's
    # watermark save must NOT clobber it (reload-before-record).
    from living_evidence.tools.state.ledger import record_run
    _store(tmp_path, watermark="2026-05-01")

    def find_fn(md):
        st = load_state(str(tmp_path))
        record_run(st, {"accepted": 5, "total": 7, "trials": 0, "rejected": 2,
                        "queued": 0, "flagged": 0}, now="2026-06-19T11:00:00Z")
        save_state(st, str(tmp_path))
        return {"accepted": 5}

    run_refresh(tmp_path, now=NOW, find_fn=find_fn, tail_stages=[])
    after = load_state(str(tmp_path))
    assert after.phases["find"].status.value == "done"          # survived
    assert after.phases["find"].counts.get("studies") == 7
    assert after.watermarks["pubmed"] == "2026-06-19"           # and watermark advanced


def test_full_ignores_watermark_and_since_overrides(tmp_path):
    _store(tmp_path, watermark="2026-05-01")
    seen = {}
    run_refresh(tmp_path, now=NOW, find_fn=lambda md: seen.update(md=md) or {},
                tail_stages=[], full=True)
    assert seen["md"] is None
    run_refresh(tmp_path, now=NOW, find_fn=lambda md: seen.update(md=md) or {},
                tail_stages=[], since="2026-01-01")
    assert seen["md"] == "2026-01-01"


def test_find_error_stops_chain(tmp_path):
    _store(tmp_path, watermark="2026-05-01")
    ran = []

    def boom(md):
        raise RuntimeError("network down")
    res = run_refresh(tmp_path, now=NOW, find_fn=boom,
                      tail_stages=[("extract", lambda: ran.append("x") or {}, True)])
    assert "error" in res["stages"]["find"]
    assert ran == []                                    # tail never ran
    # watermark NOT advanced on a failed find
    assert load_state(str(tmp_path)).watermarks["pubmed"] == "2026-05-01"


def test_hard_tail_error_stops_but_soft_collected(tmp_path):
    _store(tmp_path)
    ran = []
    tail = [
        ("extract", lambda: (_ for _ in ()).throw(ValueError("boom")), True),
        ("mismatch", lambda: ran.append("m") or {}, False),
    ]
    res = run_refresh(tmp_path, now=NOW, find_fn=lambda md: {}, tail_stages=tail)
    assert "error" in res["stages"]["extract"]
    assert "mismatch" not in res["stages"]              # hard extract failure stopped chain
    assert ran == []
