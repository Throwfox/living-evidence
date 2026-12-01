import json
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from living_evidence.tools.state.bundle import BUNDLE_EXTENSION, export_checkpoint
from living_evidence.tools.state.checkpoint import checkpoint_dir, snapshot_store
from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import (
    PhaseState,
    PhaseStatus,
    LineageEvent,
    Picos,
    Protocol,
    SCHEMA_VERSION,
    new_state,
    next_action,
    record_checkpoint,
)
from living_evidence.webapp.app import create_app

NOW = "2026-10-18T21:00:00+00:00"


def _seed_checkpoint(stores_root: Path, slug: str = "source") -> Path:
    store = stores_root / slug
    (store / "studies").mkdir(parents=True)
    (store / "claims").mkdir()
    (store / "studies" / "s_1.json").write_text(json.dumps({
        "study_id": "s_1", "extracted_schema_version": SCHEMA_VERSION,
    }), encoding="utf-8")
    (store / "claims" / "c_1.json").write_text(json.dumps({
        "claim_id": "c_1", "study_id": "s_1",
    }), encoding="utf-8")
    state = new_state(str(store), now=NOW, project_name="Web transfer source")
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
                      now=NOW, version=2)
    snapshot_store(store, "extract", 2)
    save_state(state, store)
    return store


def _client(tmp_path: Path):
    stores_root = tmp_path / "stores"
    bundles_root = tmp_path / "checkpoint-bundles"
    app = create_app(
        stores_root=str(stores_root), config_path=str(tmp_path / "config.json"),
        bundles_root=str(bundles_root),
    )
    return TestClient(app), stores_root, bundles_root


def test_home_and_checkpoints_expose_transfer_entries(tmp_path):
    client, stores_root, bundles_root = _client(tmp_path)
    _seed_checkpoint(stores_root)

    home = client.get("/")
    checkpoints = client.get("/store/source/checkpoints")

    assert home.status_code == 200
    assert "Import checkpoint" in home.text
    assert 'href="/checkpoint-bundles/import"' in home.text
    assert checkpoints.status_code == 200
    assert 'href="/store/source/checkpoints/export"' in checkpoints.text


def test_web_export_preview_and_create_bundle(tmp_path):
    client, stores_root, bundles_root = _client(tmp_path)
    _seed_checkpoint(stores_root)

    page = client.get("/store/source/checkpoints/export")
    assert page.status_code == 200
    assert "extract v2" in page.text

    preview = client.post(
        "/store/source/checkpoints/export/inspect",
        data={"checkpoint": "extract:2"},
    )
    assert preview.status_code == 200
    assert "Export preview" in preview.text
    assert "Continue at" in preview.text
    assert "normalize" in preview.text
    assert 'name="owner"' in preview.text
    inspection = __import__("re").search(
        r'name="expected_content_sha256" value="([0-9a-f]{64})"', preview.text)
    assert inspection

    created = client.post(
        "/store/source/checkpoints/export",
        data={
            "checkpoint": "extract:2",
            "expected_content_sha256": inspection.group(1),
            "owner": "Haoran",
        },
    )
    assert created.status_code == 200
    assert "Bundle created" in created.text
    bundles = list(bundles_root.glob(f"*{BUNDLE_EXTENSION}"))
    assert len(bundles) == 1
    assert f'/checkpoint-bundles/{bundles[0].name}/download' in created.text
    downloaded = client.get(f"/checkpoint-bundles/{bundles[0].name}/download")
    assert downloaded.status_code == 200
    assert downloaded.content == bundles[0].read_bytes()
    assert "attachment" in downloaded.headers["content-disposition"]
    with zipfile.ZipFile(bundles[0], "r") as archive:
        instruction_names = [name for name in archive.namelist()
                             if name.endswith("-instruction.md")]
        assert len(instruction_names) == 1
        instruction = archive.read(instruction_names[0]).decode("utf-8")
    assert "| Owner | Haoran |" in instruction
    assert "| Stage | Extract |" in instruction


def test_web_import_inspect_and_materialize_new_project(tmp_path):
    client, stores_root, bundles_root = _client(tmp_path)
    source = _seed_checkpoint(stores_root)
    exported = export_checkpoint(source, "extract", 2, output=bundles_root, now=NOW)
    bundle_name = Path(exported.bundle_path).name

    preview = client.post(
        "/checkpoint-bundles/import/inspect",
        data={"bundle_name": bundle_name, "project_name": "Imported Web Project"},
    )
    assert preview.status_code == 200
    assert "Import preview" in preview.text
    assert "extract v2" in preview.text
    # After extract the workflow continues at fidelity (144124d, 2026-11-01).
    assert "<dt>Continue at</dt><dd>fidelity</dd>" in preview.text
    assert exported.bundle_sha256 in preview.text

    imported = client.post(
        "/checkpoint-bundles/import",
        data={
            "bundle_name": bundle_name,
            "project_name": "Imported Web Project",
            "expected_bundle_sha256": exported.bundle_sha256,
        },
        follow_redirects=False,
    )
    assert imported.status_code == 303
    assert imported.headers["location"] == \
        "/store/imported-web-project?checkpoint_imported=true"

    target = stores_root / "imported-web-project"
    state = load_state(target)
    assert state.project_name == "Imported Web Project"
    assert state.active_checkpoints == {"extract": 1}
    assert (checkpoint_dir(target, "extract", 1) / "state.json").is_file()
    overview = client.get(imported.headers["location"])
    assert "Checkpoint imported." in overview.text
    assert "Check headline-to-evidence fidelity" in overview.text


def test_web_import_rejects_name_conflict_and_path_traversal(tmp_path):
    client, stores_root, bundles_root = _client(tmp_path)
    source = _seed_checkpoint(stores_root)
    exported = export_checkpoint(source, "extract", 2, output=bundles_root, now=NOW)
    bundle_name = Path(exported.bundle_path).name

    conflict = client.post(
        "/checkpoint-bundles/import/inspect",
        data={"bundle_name": bundle_name, "project_name": "Web transfer source"},
    )
    assert conflict.status_code == 409
    assert "already exists" in conflict.text

    traversal = client.post(
        "/checkpoint-bundles/import/inspect",
        data={"bundle_name": f"../{bundle_name}", "project_name": "Safe target"},
    )
    assert traversal.status_code == 400
    assert not (stores_root / "safe-target").exists()


def test_web_import_blocks_changed_or_corrupt_bundle(tmp_path):
    client, stores_root, bundles_root = _client(tmp_path)
    source = _seed_checkpoint(stores_root)
    exported = export_checkpoint(source, "extract", 2, output=bundles_root, now=NOW)
    bundle_name = Path(exported.bundle_path).name

    stale = client.post(
        "/checkpoint-bundles/import",
        data={
            "bundle_name": bundle_name,
            "project_name": "Stale preview target",
            "expected_bundle_sha256": "0" * 64,
        },
    )
    assert stale.status_code == 409
    assert "changed after preview" in stale.text
    assert not (stores_root / "stale-preview-target").exists()

    broken = bundles_root / f"broken{BUNDLE_EXTENSION}"
    broken.write_bytes(b"broken")
    preview = client.post(
        "/checkpoint-bundles/import/inspect",
        data={"bundle_name": broken.name, "project_name": "Broken bundle target"},
    )
    assert preview.status_code == 200
    assert "blocked" in preview.text
    assert "bundle_archive_invalid" in preview.text
    assert "Import as new project" not in preview.text


def test_import_lineage_drives_project_resume_stage(tmp_path):
    client, stores_root, bundles_root = _client(tmp_path)
    store = stores_root / "historical"
    state = new_state(str(store), now=NOW, project_name="Historical import")
    state.protocol = Protocol(
        research_question="Question", picos=Picos(outcome="outcome"),
        scope_string="scope",
    )
    state.phases["find"] = PhaseState(status=PhaseStatus.pending)
    state.phases["extract"] = PhaseState(status=PhaseStatus.done)
    state.phases["normalize"] = PhaseState(status=PhaseStatus.blocked)
    state.lineage.append(LineageEvent(
        date=NOW, kind="checkpoint-bundle-import",
        detail=json.dumps({"next_stage": "normalize"}),
    ))
    save_state(state, store)

    home = client.get("/")
    overview = client.get("/store/historical")

    assert "Next: Normalize claims" in home.text
    assert "Normalize study terminology" in overview.text
    assert 'href="/store/historical/normalize"' in overview.text
    assert next_action(state) == \
        "Continue the imported project with `normalize` and complete its gate."
