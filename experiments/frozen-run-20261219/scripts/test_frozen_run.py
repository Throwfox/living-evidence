"""Tests of the frozen run's pause rules and of the watching itself (no model call, no network)."""
import json
import os
import shutil
import sys
import textwrap
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import frozen_run as fr  # noqa: E402

DEV_STORE = Path.home() / "living-evidence-work" / "dev3-recheck-20261218" / "store"


def study(sid, **over):
    row = {"study_id": sid, "state": "extracted", "chunks": 4, "chunks_failed": 0, "claims": 30, "drafts": 40,
           "single_extractor": 0, "judge_drafts": 60, "judge_dropped": 0, "scope_drops": 0,
           "scope_drop_examples": [], "not_verified": 2, "verifier_failures": 0, "trace_usd": 1.0}
    row.update(over)
    return row


def rules(rows, spent=None, total=None, **limits):
    pauses, flags, totals = fr.evaluate(rows, {**fr.LIMITS, **limits}, spent, total)
    return [rule for rule, _ in pauses], flags, totals


def test_a_sound_run_trips_nothing():
    rows = [study(f"s_{i:02d}") for i in range(40)]
    tripped, flags, totals = rules(rows, total=400)
    assert tripped == [] and flags == []
    assert totals["chunks_done"] == 160 and totals["claims"] == 1200


def test_two_studies_failing_outright_pause_the_run():
    rows = [study("s_01"), study("s_02", state="failed", error="model unreachable", claims=0),
            study("s_03", state="failed", error="model unreachable", claims=0)]
    assert "api" in rules(rows)[0]
    assert "api" not in rules(rows[:2])[0]


def test_failed_chunks():
    rows = [study(f"s_{i:02d}") for i in range(20)]
    rows[3]["chunks_failed"] = rows[7]["chunks_failed"] = 1
    assert "chunks" not in rules(rows)[0]               # 2 of 80
    rows[9]["chunks_failed"] = 1
    assert "chunks" in rules(rows)[0]                   # 3 of 80 = 3.75%
    assert "chunks" in rules([study("s_01"), study("s_02", chunks_failed=2)])[0]   # half of one study


def test_scope_drops_in_one_study_or_in_all():
    assert "scope_drops" in rules([study("s_01", scope_drops=5, scope_drop_examples=["out of scope"])])[0]
    spread = [study(f"s_{i:02d}", scope_drops=1) for i in range(11)]
    assert "scope_drops" not in rules(spread)[0]
    assert "scope_drops" in rules(spread + [study("s_99", scope_drops=1)])[0]


def test_scope_reason_wording():
    assert fr.SCOPE_REASON.search("All-cause mortality is not a cancer-related outcome; out of scope per protocol")
    assert not fr.SCOPE_REASON.search("B3 bundles 14 distinct cancer outcomes into a single omnibus claim")
    assert not fr.SCOPE_REASON.search("a count in one group, not an effect estimate comparing the groups")


def test_verification_and_zero_claim_rules():
    rows = [study(f"s_{i:02d}", not_verified=7) for i in range(6)]       # 42 of 180 = 23%
    assert "verify" in rules(rows)[0]
    assert "verify" not in rules(rows[:4])[0]                            # under 150 claims
    empty = [study(f"s_{i:02d}", claims=0, not_verified=0) for i in range(5)]
    assert "zero_claims" in rules(empty)[0]
    assert "zero_claims" not in rules(empty[:4])[0]


def test_cost_rules_rate_is_the_extraction_calls_own_cost():
    """$/chunk = the studies' traced cost x 1.12; money spent on anything else (figure reading,
    checks) counts in the total once and is not multiplied by the chunks left."""
    def rows(usd):
        return [study(f"s_{i:02d}", trace_usd=usd) for i in range(20)]   # 80 chunks, 320 left of 400
    assert "cost_rate" in rules(rows(2.25), spent=50.0, total=400)[0]    # 4 chunks at $0.63
    tripped, _, totals = rules(rows(1.50), spent=40.0, total=400)        # $0.42 a chunk -> 40 + 134
    assert tripped == ["projection"] and totals["usd_per_chunk"] == 0.42
    assert rules(rows(1.0), spent=30.0, total=400)[0] == []              # $0.28 a chunk -> 30 + 90
    # the first four studies of the real run: 14 chunks of 445, $1.78 traced, $6.44 on the key
    # ($4.6 of it figure reading). The old rule said $0.46 a chunk and projected $204.70.
    _, _, totals = rules([study("s_first4", chunks=14, trace_usd=1.78)], spent=6.44, total=445)
    assert totals["usd_per_chunk"] == 0.142 and 67 < totals["projected_total_usd"] < 69


def test_fallback_and_judge_drop_share():
    rows = [study(f"s_{i:02d}") for i in range(10)]
    rows[0]["single_extractor"] = 5                                      # 5 of 40
    assert "fallback" in rules(rows)[0]
    rows[0]["single_extractor"] = 0
    rows[0]["judge_failed"] = 5                                          # judge reply unusable, 5 of 40
    tripped, flags, totals = rules(rows)
    assert "fallback" in tripped and totals["judge_failed_chunks"] == 5
    assert any("judge reply unusable" in text for _, text in flags)
    rows[0]["judge_failed"] = 1                                          # 1 of 40: a flag, no pause
    tripped, flags, _ = rules(rows)
    assert "fallback" not in tripped and any("judge reply unusable" in text for _, text in flags)
    rows[0]["judge_failed"] = 0
    for r in rows:
        r["judge_dropped"] = 20                                          # 200 of 600
    assert "judge_drops" in rules(rows)[0]


@pytest.mark.skipif(not DEV_STORE.exists(), reason="needs the dev re-check store of 2026-12-18")
def test_watching_a_stand_in_pipeline_pauses_on_the_dev_paper_the_judge_emptied(tmp_path, monkeypatch):
    """Replays the 12/18 dev run through the real watching loop: a stand-in for the pipeline
    prints the progress lines and puts each study's records in place. W2-16, W2-05 and W2-19
    pass; W2-02 (the judge dropped 36 results for scope) must stop the run before the next study."""
    run = tmp_path / "run"
    store = run / "store"
    (store / "_audit" / "runs").mkdir(parents=True)
    for name in ("studies", "claims", "fulltext"):
        os.symlink(DEV_STORE / name, store / name)
    source = sorted((DEV_STORE / "_audit" / "runs").glob("extract-*"))[-1]
    order = sorted(p.stem for p in (DEV_STORE / "studies").glob("s_*.json"))
    stand_in = tmp_path / "stand_in.py"
    stand_in.write_text(textwrap.dedent(f"""
        import shutil, sys, time
        from pathlib import Path
        source, target = Path({str(source)!r}), Path({str(store)!r}) / "_audit" / "runs" / "extract-standin"
        order = {order!r}
        for k, sid in enumerate(order + ["s_ffffffffff"], 1):
            print(f"extract: {{k}}/{{len(order) + 1}} — {{sid}}", file=sys.stderr, flush=True)
            if sid == "s_ffffffffff":
                time.sleep(120)        # the run must be stopped here
                sys.exit(7)
            calls = json_names = None
            for part in ("fulltext-resolution", "chunk-completion", "chunk-plans"):
                (target / part).mkdir(parents=True, exist_ok=True)
                if (source / part / f"{{sid}}.json").exists():
                    shutil.copy(source / part / f"{{sid}}.json", target / part / f"{{sid}}.json")
            (target / "calls").mkdir(parents=True, exist_ok=True)
            import json
            call = json.loads((source / "calls" / f"extractor-{{sid}}.json").read_text())
            for link in call["final_node_links"]:
                name = "verifier-" + Path(link).stem + ".json"
                shutil.copy(source / "calls" / name, target / "calls" / name)
            shutil.copy(source / "calls" / f"extractor-{{sid}}.json", target / "calls" / f"extractor-{{sid}}.json")
            time.sleep(0.5)
        """), encoding="utf-8")
    # 0.65: W2-16 (16 of a best 23) must pass here, so that the run reaches W2-02
    watch = fr.Watch(run, {**fr.LIMITS, "canary_share_of_reference": 0.65}, [])
    watch.info["chunks_total"] = 32
    code = fr.watched_extract(watch, [sys.executable, str(stand_in)])
    assert code == 4
    status = json.loads((run / "watch" / "status.json").read_text())
    assert status["state"] == "paused" and status["paused_by"] in ("canary", "scope_drops")
    assert "W2-02" in status["reason"] or "scope" in status["reason"]
    assert set(status["canary"]) == {"W2-16", "W2-05", "W2-19", "W2-02"}
    assert (run / "PAUSED.txt").exists()
    rows = [json.loads(x) for x in (run / "watch" / "progress.jsonl").read_text().splitlines()]
    assert [r["study_id"] for r in rows] == order and rows[2]["claims"] == 331


def _gold_sheets_present(pmid):
    import gold_match_strict as gm
    sets = json.loads((Path(fr.HERE) / "gold_sets.json").read_text(encoding="utf-8"))
    files = [g["file"] for p in sets["sets"]["dev"]["papers"] if p["pmid"] == pmid for g in p["gold"]]
    return bool(files) and all((gm.ROOT / f).exists() for f in files)


@pytest.mark.skipif(not DEV_STORE.exists() or not _gold_sheets_present("42389160"),
                    reason="needs the dev re-check store of 2026-12-18 and the W2-16 gold sheets (LE_GOLD_ROOT)")
def test_the_85_percent_line_would_have_paused_on_w2_16_of_the_dev_run(tmp_path):
    """W2-16 gave 16 strict true positives on 12/18 against a best of 23: fine at 65%, a pause at 85%."""
    ok, text = fr.canary(DEV_STORE, "42389160", tmp_path, {**fr.LIMITS, "canary_share_of_reference": 0.65})
    assert ok is True and "16 of 23" in text
    ok, text = fr.canary(DEV_STORE, "42389160", tmp_path, dict(fr.LIMITS))
    assert fr.LIMITS["canary_share_of_reference"] == 0.85 and ok is False and "best dev result 23, pause under 19.6" in text
    for pmid, floor in (("41749007", 13.6), ("39796706", 56.1)):            # W2-05 15, W2-19 65: both pass
        ok, _ = fr.canary(DEV_STORE, pmid, tmp_path, dict(fr.LIMITS))
        assert ok is True


def test_redo_marks_a_finished_study_once_and_keeps_a_copy(tmp_path):
    run = tmp_path / "run"
    (run / "store" / "studies").mkdir(parents=True)
    study = {"study_id": "s_1", "claims": ["c_1"], "extraction_coverage": {"extraction_signature": "abc", "coverage_status": "complete"}}
    (run / "store" / "studies" / "s_1.json").write_text(json.dumps(study))
    (run / "store" / "studies" / "s_2.json").write_text(json.dumps({"study_id": "s_2", "claims": []}))
    args = ["redo", "--run", str(run), "--reason", "verifier window", "s_1", "s_2"]
    assert fr.main(args) == 0 and fr.main(args) == 0                     # the second time changes nothing
    after = json.loads((run / "store" / "studies" / "s_1.json").read_text())
    signature = after["extraction_coverage"]["extraction_signature"]
    assert signature.startswith("redo-") and signature.endswith(":abc") and signature.count("redo-") == 1
    assert after["claims"] == ["c_1"]
    assert len(list((run / "watch" / "redo" / "s_1").glob("s_1.study_before_redo_*.json"))) == 1
    assert json.loads((run / "store" / "studies" / "s_2.json").read_text()) == {"study_id": "s_2", "claims": []}
    assert "verifier window" in (run / "watch" / "watch.log").read_text()
    (run / "watch" / "supervisor.pid").write_text(str(os.getpid()))        # a run is going: refuse
    assert fr.main(["redo", "--run", str(run), "--reason", "x", "s_1"]) == 2



# ---- a pass that only verifies again is compared with a copy of the store (2026-12-19)

def _store(root, claims):
    """A store with one study s_1 whose claims have the given verification status."""
    (root / "studies").mkdir(parents=True)
    (root / "claims").mkdir()
    (root / "studies" / "s_1.json").write_text(json.dumps({
        "study_id": "s_1", "claims": list(claims),
        "extraction_coverage": {"extraction_signature": "abc"}}))
    for cid, status in claims.items():
        (root / "claims" / f"{cid}.json").write_text(json.dumps({"extraction_check": {"status": status}}))
    return root


def test_a_study_done_again_is_compared_with_the_copy(tmp_path):
    before = _store(tmp_path / "copy", {"c_1": "verified", "c_2": "verified", "c_3": "mismatch", "c_4": "unsupported"})
    after = _store(tmp_path / "store", {"c_1": "verified", "c_2": "unsupported", "c_3": "verified", "c_4": "unsupported"})
    changes = fr.compare_with_before(after, before, "s_1")
    assert changes == {"claims_before": 4, "claims_now": 4, "gone": 0, "new": 0, "verified_before": 2,
                       "verified_now": 2, "lost": ["c_2"], "gained": 1}
    assert fr.changes_pause("s_1", changes, fr.LIMITS) is None           # one claim lost: logged, no pause
    assert fr.compare_with_before(after, before, "s_9") is None          # not in the copy: nothing to compare
    assert fr.changes_pause("s_9", None, fr.LIMITS) is None


def test_claims_that_are_not_the_same_ones_pause_the_run(tmp_path):
    before = _store(tmp_path / "copy", {"c_1": "verified", "c_2": "verified"})
    after = _store(tmp_path / "store", {"c_1": "verified", "c_7": "verified", "c_8": "verified"})
    changes = fr.compare_with_before(after, before, "s_1")
    assert (changes["gone"], changes["new"]) == (1, 2)
    assert "2 claims before this pass, 3 now" in fr.changes_pause("s_1", changes, fr.LIMITS)


def test_many_verified_claims_lost_in_one_study_pause_the_run():
    def changes(lost, verified_before):
        return {"claims_before": verified_before, "claims_now": verified_before, "gone": 0, "new": 0,
                "verified_before": verified_before, "verified_now": verified_before - lost,
                "lost": [f"c_{i}" for i in range(lost)], "gained": 0}
    assert fr.changes_pause("s_1", changes(3, 6), fr.LIMITS) is None       # three: as on the dev papers
    assert fr.changes_pause("s_1", changes(4, 300), fr.LIMITS) is None     # four of 300: under 10%
    assert "4 of 30 claims that were verified" in fr.changes_pause("s_1", changes(4, 30), fr.LIMITS)


def test_verified_claims_lost_over_all_studies_done_again():
    def row(i, lost):
        return study(f"s_{i:02d}", finished=f"2026-12-19T22:{i:02d}:00Z", changes={
            "claims_before": 30, "claims_now": 30, "gone": 0, "new": 0, "verified_before": 28,
            "verified_now": 28 - lost + 2, "lost": [f"c_{i}_{k}" for k in range(lost)], "gained": 2})
    quiet = [row(i, 0) for i in range(8)] + [row(8, 3)]                    # 3 of 252: about 1%
    tripped, _flags, totals = rules(quiet)
    assert "changes" not in tripped
    assert totals["compared_with_before"] == {"studies": 9, "claims_before": 270, "claims_now": 270, "claims_gone": 0,
                                              "claims_new": 0, "verified_before": 252, "verified_now": 267,
                                              "verified_lost": 3, "verified_gained": 18}
    assert "changes" in rules([row(i, 1) for i in range(9)])[0]            # 9 of 252: over 3%
    assert "changes" not in rules([row(i, 1) for i in range(4)])[0]        # under 150 verified claims yet
    assert "compared_with_before" not in rules([study("s_01")])[2]         # a first pass: nothing compared


def test_redo_all_records_the_copy_to_compare_with(tmp_path):
    run = tmp_path / "run"
    _store(run / "store", {"c_1": "verified"})
    (run / "store" / "studies" / "s_2.json").write_text(json.dumps({"study_id": "s_2", "claims": []}))
    copy = _store(tmp_path / "copy", {"c_1": "verified"})
    assert fr.main(["redo", "--run", str(run), "--reason", "verification changes", "--all",
                    "--compare-with", str(tmp_path / "nothing")]) == 2    # not a copy of the store: refused
    assert fr.main(["redo", "--run", str(run), "--reason", "verification changes", "--all",
                    "--compare-with", str(copy)]) == 0
    info = json.loads((run / "watch" / "run_info.json").read_text())
    assert info["compare_with"] == str(copy.resolve())
    marked = json.loads((run / "store" / "studies" / "s_1.json").read_text())
    assert marked["extraction_coverage"]["extraction_signature"].startswith("redo-")
    assert json.loads((run / "store" / "studies" / "s_2.json").read_text()) == {"study_id": "s_2", "claims": []}


def test_rows_are_read_in_the_order_the_studies_were_last_finished(tmp_path):
    run = tmp_path / "run"
    (run / "store" / "studies").mkdir(parents=True)
    for sid in ("s_1", "s_2", "s_3"):
        (run / "store" / "studies" / f"{sid}.json").write_text("{}")
    w = fr.Watch(run, fr.LIMITS, [])
    for sid, when in (("s_1", "2026-12-19T10:00:00Z"), ("s_2", "2026-12-19T10:05:00Z"), ("s_3", "2026-12-19T10:09:00Z"),
                      ("s_1", "2026-12-19T22:00:00Z")):                    # s_1 is done again later
        w.save_row(study(sid, finished=when))
    assert [r["study_id"] for r in w.ordered_rows()] == ["s_2", "s_3", "s_1"]


def test_a_study_that_is_extracted_again_is_compared_by_its_number_of_claims():
    def changes(before, now_):
        return {"claims_before": before, "claims_now": now_, "gone": before, "new": now_,
                "verified_before": 0, "verified_now": 0, "lost": [], "gained": 0}
    assert fr.changes_pause("s_1", changes(42, 47), fr.LIMITS, reextracted=True) is None
    assert "42 claims before this pass, 20 now" in fr.changes_pause("s_1", changes(42, 20), fr.LIMITS, reextracted=True)
    assert fr.changes_pause("s_1", changes(42, 47), fr.LIMITS) is not None        # not announced: pause
