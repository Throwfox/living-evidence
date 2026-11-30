import json

from living_evidence.tools.schema.cli import main
from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import (
    PhaseStatus, new_state, record_extract, record_fulltext_acquisition,
)


def _receipt():
    return {
        "studies_total": 2, "fulltext_verified": 1, "newly_acquired": 1,
        "pending_extraction": 1,
        "needs_fulltext": [{"study_id": "s_2", "disposition": "invalid_fulltext"}],
        "fulltext_errors": [],
        "fulltext_disposition_counts": {"identity_verified": 1, "invalid_fulltext": 1},
        "fulltext_recovery_disposition_counts": {"invalid_fulltext": 1, "tdm_only": 1},
        "fulltext_resolutions": [], "run_id": "acquire-test",
    }


def test_acquisition_cli_runs_without_llm_key_and_keeps_extract_pending(tmp_path, monkeypatch, capsys):
    from living_evidence.tools.pipeline import extract_run
    from living_evidence.agent.dual_extractor import DualExtractorReconciler

    store = tmp_path / "store"
    state = new_state(str(store), now="2026-11-27T00:00:00Z")
    save_state(state, store)
    cfg = tmp_path / "config.json"
    cfg.write_text('{}')
    calls = []

    def acquire(store_dir, **kwargs):
        calls.append((store_dir, kwargs))
        return _receipt()

    def no_llm(*args, **kwargs):
        raise AssertionError("Source acquisition must not instantiate an LLM")

    monkeypatch.setattr(extract_run, "run_acquire_fulltext", acquire)
    monkeypatch.setattr(DualExtractorReconciler, "__init__", no_llm)
    assert main(["acquire-fulltext", "--store", str(store), "--config", str(cfg),
                 "--study-id", "s_2"]) == 0
    assert json.loads(capsys.readouterr().out)["fulltext_verified"] == 1
    assert calls[0][1]["study_ids"] == ["s_2"]
    assert calls[0][1]["unpaywall_email"] is None
    assert callable(calls[0][1]["openalex_fetch"])
    after = load_state(store)
    assert after.phases["extract"].status == state.phases["extract"].status
    assert after.phases["extract"].status != PhaseStatus.done
    assert after.phases["extract"].counts["fulltext_tdm_only"] == 1
    assert after.lineage[-1].kind == "fulltext_acquisition"


def test_source_recovery_does_not_overwrite_completed_claim_counts(tmp_path):
    state = new_state(str(tmp_path), now="2026-11-27T00:00:00Z")
    record_extract(state, {"studies_extracted": 1, "claims": 23}, now="2026-11-27T00:01:00Z")
    record_fulltext_acquisition(state, _receipt(), now="2026-11-27T00:02:00Z")
    assert state.phases["extract"].status == PhaseStatus.done
    assert state.phases["extract"].counts["claims"] == 23
    assert state.phases["extract"].counts["fulltext_verified"] == 1


def test_extract_ledger_preserves_secondary_source_recovery_status(tmp_path):
    state = new_state(str(tmp_path), now="2026-11-27T00:00:00Z")
    record_extract(state, _receipt(), now="2026-11-27T00:02:00Z")
    assert state.phases["extract"].counts["fulltext_tdm_only"] == 1


def test_selected_acquisition_does_not_replace_store_wide_counts(tmp_path):
    state = new_state(str(tmp_path), now="2026-11-27T00:00:00Z")
    record_fulltext_acquisition(state, _receipt(), now="2026-11-27T00:02:00Z")
    partial = {**_receipt(), "selected_study_ids": ["s_2"], "fulltext_verified": 0}
    record_fulltext_acquisition(state, partial, now="2026-11-27T00:03:00Z")
    assert state.phases["extract"].counts["fulltext_verified"] == 1
    assert state.lineage[-1].kind == "fulltext_acquisition"
