"""A checkpoint at the dashboard stage, exported and imported with its synthesis."""
import json

from living_evidence.tools.dashboard.build import build_dashboard
from living_evidence.tools.schema.cli import main
from living_evidence.tools.state.checkpoint import checkpoint_dir
from living_evidence.tools.state.importer import inspect_checkpoint
from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.step_status import step_statuses
from living_evidence.tools.state.ledger import (
    SCHEMA_VERSION, PhaseState, PhaseStatus, Picos, Protocol, new_state, next_action,
)

NOW = "2026-12-02T12:00:00+00:00"


def _synthesised_store(tmp_path):
    from living_evidence.tools.synthesis.profile import load_profile
    from living_evidence.tools.synthesis.synthesize import run_synthesis
    from tests.test_synthesis_run import VOCAB, _Store
    s = _Store(tmp_path / "source")
    for study_id in ("s_1", "s_2"):
        s.study(study_id, extracted_schema_version=SCHEMA_VERSION)
    s.finding("c_1", "s_1", value=0.8, ci=(0.6, 0.95), label={})
    s.finding("c_2", "s_2", value=1.2, ci=(0.9, 1.6), label={})
    cache = s.root / "_audit" / "model-cache"
    cache.mkdir(parents=True)
    (cache / "estimate-labels.jsonl").write_text('{"key": "k", "json": {}}\n', encoding="utf-8")
    state = new_state(str(s.root), now=NOW, project_name="GLP-1 and cancer")
    state.protocol = Protocol(research_question="q", picos=Picos(population="adults"),
                              scope_string="GLP-1 RA and cancer")
    for phase, counts in (("find", {"studies": 2}), ("extract", {"studies_extracted": 2, "claims": 2}),
                          ("normalize", {"claims": 2}), ("aggregate", {"questions": 1})):
        state.phases[phase] = PhaseState(status=PhaseStatus.done, counts=counts, last_run=NOW)
    save_state(state, s.root)
    run_synthesis(s.root, load_profile(), VOCAB)
    build_dashboard(s.root)
    return s.root


def test_a_dashboard_checkpoint_holds_the_synthesis_and_is_complete(tmp_path, capsys):
    store = _synthesised_store(tmp_path)
    capsys.readouterr()
    assert main(["checkpoint-create", "--store", str(store), "--phase", "dashboard"]) == 0
    assert json.loads(capsys.readouterr().out)["version"] == 1
    snapshot = checkpoint_dir(store, "dashboard", 1)
    for relative in ("synthesis/synthesis.json", "standard_codes/c_1.json",
                     "estimate_labels/c_1.json", "dashboard.html",
                     "_audit/model-cache/estimate-labels.jsonl"):
        assert (snapshot / relative).is_file(), relative
    inspection = inspect_checkpoint(store, "dashboard", 1)
    assert inspection.compatible and inspection.selected_phase_complete
    assert inspection.downstream_ready and not inspection.requires_reextract


def test_a_dashboard_checkpoint_needs_a_synthesis(tmp_path, capsys):
    store = _synthesised_store(tmp_path)
    (store / "synthesis" / "synthesis.json").unlink()
    capsys.readouterr()
    assert main(["checkpoint-create", "--store", str(store), "--phase", "dashboard"]) == 1
    assert "group-by-question" in json.loads(capsys.readouterr().out)["error"]
    assert not checkpoint_dir(store, "dashboard", 1).exists()


def test_a_bundle_at_the_dashboard_stage_opens_after_import_with_no_model(tmp_path, capsys):
    store = _synthesised_store(tmp_path)
    assert main(["checkpoint-create", "--store", str(store), "--phase", "dashboard"]) == 0
    bundles = tmp_path / "bundles"
    assert main(["checkpoint-export", "--store", str(store), "--phase", "dashboard",
                 "--version", "1", "--output", str(bundles)]) == 0
    bundle = next(bundles.glob("*.lecp.zip"))
    target = tmp_path / "colleague"
    capsys.readouterr()
    assert main(["checkpoint-bundle-import", str(bundle), "--target-store", str(target)]) == 0

    assert (target / "dashboard.html").is_file()
    assert (target / "synthesis" / "synthesis.json").is_file()
    result = build_dashboard(target)                 # rebuilt after import: still current
    assert result["tabs"] == ["questions"] and result.get("synthesis_stale") is None
    assert step_statuses(target, load_state(target))["synthesize"] == "done"
    assert "completeness-check" not in next_action(load_state(target), target)   # never run there, and no step


def test_the_bundle_and_the_importer_agree_on_which_phases_travel():
    from living_evidence.tools.state import bundle, importer
    assert bundle._PHASE_TO_STATE == importer._PHASE_TO_STATE
