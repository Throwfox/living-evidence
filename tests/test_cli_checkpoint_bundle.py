import json
from pathlib import Path

from living_evidence.tools.schema import cli
from living_evidence.tools.state.bundle import BUNDLE_EXTENSION
from living_evidence.tools.state.checkpoint import checkpoint_dir, snapshot_store
from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import (
    PhaseState,
    PhaseStatus,
    Picos,
    Protocol,
    SCHEMA_VERSION,
    new_state,
    record_checkpoint,
)

NOW = "2026-10-18T20:00:00+00:00"


def _seed_checkpoint(tmp_path: Path) -> Path:
    store = tmp_path / "source-store"
    (store / "studies").mkdir(parents=True)
    (store / "claims").mkdir()
    (store / "studies" / "s_1.json").write_text(json.dumps({
        "study_id": "s_1", "extracted_schema_version": SCHEMA_VERSION,
    }), encoding="utf-8")
    (store / "claims" / "c_1.json").write_text(json.dumps({
        "claim_id": "c_1", "study_id": "s_1",
    }), encoding="utf-8")
    state = new_state(str(store), now=NOW, project_name="CLI bundle project")
    state.protocol = Protocol(
        research_question="Does treatment affect outcomes?",
        picos=Picos(population="adults", intervention="treatment",
                    comparator="control", outcome="outcome"),
        scope_string="treatment and outcome",
    )
    state.phases["find"] = PhaseState(
        status=PhaseStatus.done, counts={"studies": 1}, last_run=NOW)
    state.phases["extract"] = PhaseState(
        status=PhaseStatus.done,
        counts={"studies_extracted": 1, "claims": 1}, last_run=NOW)
    save_state(state, store)
    record_checkpoint(state, "extract", config={}, counts={"claims": 1},
                      now=NOW, version=3)
    snapshot_store(store, "extract", 3)
    save_state(state, store)
    return store


def test_checkpoint_bundle_cli_round_trip(tmp_path, capsys):
    source = _seed_checkpoint(tmp_path)
    bundle_root = tmp_path / "bundles"

    rc = cli.main([
        "checkpoint-export", "--store", str(source), "--phase", "extract",
        "--version", "3", "--output", str(bundle_root), "--owner", "Haoran",
    ])
    assert rc == 0
    exported = json.loads(capsys.readouterr().out)
    bundle = Path(exported["bundle_path"])
    assert bundle.name.endswith(BUNDLE_EXTENSION)
    assert exported["manifest"]["owner"] == "Haoran"
    assert exported["manifest"]["instruction"]["path"].endswith("-instruction.md")

    rc = cli.main(["checkpoint-bundles", "--root", str(bundle_root)])
    assert rc == 0
    assert json.loads(capsys.readouterr().out) == [str(bundle)]

    target = tmp_path / "imported-store"
    rc = cli.main([
        "checkpoint-bundle-inspect", str(bundle), "--target-store", str(target),
    ])
    assert rc == 0
    inspection = json.loads(capsys.readouterr().out)
    assert inspection["compatible"] is True
    assert inspection["next_stage"] == "fidelity"

    rc = cli.main([
        "checkpoint-bundle-inspect", str(bundle), "--target-store", str(target),
        "--format", "text",
    ])
    assert rc == 0
    text = capsys.readouterr().out
    assert "Checkpoint: extract v3" in text
    assert "Next step: completeness-check" in text

    rc = cli.main([
        "checkpoint-bundle-import", str(bundle), "--target-store", str(target),
        "--project-name", "Imported CLI project", "--dry-run",
    ])
    assert rc == 0
    dry_run = json.loads(capsys.readouterr().out)
    assert dry_run["dry_run"] is True
    assert dry_run["imported"] is False
    assert not target.exists()

    rc = cli.main([
        "checkpoint-bundle-import", str(bundle), "--target-store", str(target),
        "--project-name", "Imported CLI project",
    ])
    assert rc == 0
    imported = json.loads(capsys.readouterr().out)
    assert imported["imported"] is True
    state = load_state(target)
    assert state.project_name == "Imported CLI project"
    assert state.active_checkpoints == {"extract": 1}
    assert (checkpoint_dir(target, "extract", 1) / "state.json").is_file()


def test_checkpoint_bundle_cli_blocks_existing_target(tmp_path, capsys):
    source = _seed_checkpoint(tmp_path)
    bundle = tmp_path / f"fixture{BUNDLE_EXTENSION}"
    assert cli.main([
        "checkpoint-export", "--store", str(source), "--phase", "extract",
        "--version", "3", "--output", str(bundle),
    ]) == 0
    capsys.readouterr()
    target = tmp_path / "existing"
    target.mkdir()

    rc = cli.main([
        "checkpoint-bundle-import", str(bundle), "--target-store", str(target),
        "--dry-run",
    ])

    assert rc == 1
    result = json.loads(capsys.readouterr().out)
    assert "target_store_exists" in {
        item["code"] for item in result["inspection"]["issues"]
    }


def test_checkpoint_bundle_cli_reports_corrupt_archive(tmp_path, capsys):
    broken = tmp_path / f"broken{BUNDLE_EXTENSION}"
    broken.write_bytes(b"not a zip archive")

    rc = cli.main(["checkpoint-bundle-inspect", str(broken)])

    assert rc == 1
    result = json.loads(capsys.readouterr().out)
    assert result["compatible"] is False
    assert "bundle_archive_invalid" in {item["code"] for item in result["issues"]}
