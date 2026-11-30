"""The source status view keeps per-study history across independent runs."""
from concurrent.futures import ThreadPoolExecutor
import json

import pytest

from living_evidence.tools.sources.fulltext_status import update_fulltext_status


def _record(sid, *, day=27, allowed=False):
    return {
        "study_id": sid, "checked_at": f"2026-11-{day:02d}T12:00:00+00:00",
        "checked_run_id": f"run-{day}", "extraction_allowed": allowed,
        "disposition": "local_verified" if allowed else "tdm_only",
    }


def test_status_merges_selected_studies_and_ignores_late_older_updates(tmp_path):
    first = _record("s_1")
    other = _record("s_2")
    update_fulltext_status(tmp_path, [first, other])
    verified = _record("s_1", day=28, allowed=True)
    update_fulltext_status(tmp_path, [verified])
    result = update_fulltext_status(tmp_path, [first])
    assert result["studies"] == {"s_1": verified, "s_2": other}
    assert json.loads((tmp_path / "status.json").read_text()) == result


def test_status_migrates_previous_full_receipt_before_selected_update(tmp_path):
    legacy = {
        "run_id": "old-acquisition",
        "fulltext_resolutions": [
            {"study_id": "s_1", "extraction_allowed": False, "disposition": "closed_access"},
            {"study_id": "s_2", "extraction_allowed": False, "disposition": "tdm_only",
             "source_dispositions": {"pmc_cloud": ["tdm_only"]}},
        ],
        "needs_fulltext": [{"study_id": "s_2", "disposition": "closed_access"}],
        "fulltext_errors": [{"study_id": "s_3", "disposition": "transient_error"}],
    }
    (tmp_path / "acquisition.json").write_text(json.dumps(legacy))
    # The receipt is historical, before the newly completed source check.
    import os
    os.utime(tmp_path / "acquisition.json", (1_700_000_000, 1_700_000_000))
    new = _record("s_1", allowed=True)
    result = update_fulltext_status(tmp_path, [new])
    assert result["studies"]["s_1"] == new
    assert result["studies"]["s_2"]["source_dispositions"] == {"pmc_cloud": ["tdm_only"]}
    assert result["studies"]["s_2"]["checked_run_id"] == "old-acquisition"
    assert result["studies"]["s_3"]["disposition"] == "transient_error"
    assert result["studies"]["s_3"]["extraction_allowed"] is False


def test_status_concurrent_writers_do_not_lose_other_studies(tmp_path):
    records = [_record(f"s_{i}") for i in range(16)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda row: update_fulltext_status(tmp_path, [row]), records))
    result = json.loads((tmp_path / "status.json").read_text())
    assert result["studies"] == {row["study_id"]: row for row in records}
    assert not list(tmp_path.glob(".status-*.tmp"))


def test_status_replace_failure_preserves_previous_map(tmp_path, monkeypatch):
    original = update_fulltext_status(tmp_path, [_record("s_1")])
    replace = type(tmp_path).replace

    def fail_status(path, target):
        if target.name == "status.json":
            raise OSError("simulated status replace failure")
        return replace(path, target)

    monkeypatch.setattr(type(tmp_path), "replace", fail_status)
    with pytest.raises(OSError, match="status replace failure"):
        update_fulltext_status(tmp_path, [_record("s_2")])
    assert json.loads((tmp_path / "status.json").read_text()) == original
    assert not list(tmp_path.glob(".status-*.tmp"))


def test_status_corruption_is_reported_without_overwriting_saved_history(tmp_path):
    damaged = '{"schema_version": 1, "studies": '
    (tmp_path / "status.json").write_text(damaged)
    with pytest.raises(OSError, match="cannot read status.json"):
        update_fulltext_status(tmp_path, [_record("s_1")])
    assert (tmp_path / "status.json").read_text() == damaged
