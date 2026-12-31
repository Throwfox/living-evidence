"""Backups of a project, and the package that shares it."""
import json
import zipfile
from datetime import datetime, timezone

import pytest

from living_evidence.tools.schema.cli import main
from living_evidence.tools.state import saved
from living_evidence.tools.state.checkpoint import checkpoint_dir, restore_checkpoint, snapshot_store
from living_evidence.tools.state.importer import import_checkpoint_bundle, inspect_checkpoint
from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import record_checkpoint
from tests.test_dashboard_checkpoint import _synthesised_store


@pytest.fixture
def store(tmp_path):
    return _synthesised_store(tmp_path)


def _files(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*")
            if p.is_file() and "_checkpoints" not in p.parts}


def test_a_backup_has_a_name_a_note_and_its_contents(store):
    (store / ".progress.json").write_text('{"done": false}', encoding="utf-8")
    made = saved.save_backup(store, name="Before cleaning", note="see <paper>")
    [row] = saved.list_backups(store)
    assert (row["name"], row["note"], row["automatic"]) == ("Before cleaning", "see <paper>", False)
    assert row["key"] == made["key"] and (row["findings"], row["studies"]) == (2, 2)
    snapshot = checkpoint_dir(store, *saved.parse_key(row["key"]))
    assert row["bytes"] == sum(p.stat().st_size for p in snapshot.rglob("*") if p.is_file())
    assert not (snapshot / ".progress.json").exists()            # belongs to the run, not the project


def test_a_backup_without_a_name_gets_the_project_and_the_date(store):
    day = datetime(2026, 12, 7, 15, tzinfo=timezone.utc)
    assert saved.default_name("GLP-1", day) == "GLP-1 · Dec 7, 2026"
    saved.save_backup(store, name="  ")
    assert saved.list_backups(store)[0]["name"].startswith("GLP-1 and cancer · ")


@pytest.mark.parametrize("phase,config,name,note", [
    ("extract", {}, "After Extract", None),
    ("ingest", {}, "After Extract", None),
    ("fidelity", {}, "After the check against the abstracts", None),
    ("find", {}, "After Find & screen", None),
    ("dashboard", {"profile": None}, "After Dashboard", None),
    ("mismatch", {}, "After an older step", None),
    ("normalize", {}, "After an older step", None),
    ("extract", {"reason": "checkpoint-bundle-import"}, "As imported", None),
    ("protocol", {"reason": "before-protocol-change"}, "Before the protocol changed", None),
    ("mismatch", {"reason": "pre-restore-safety-net", "restoring_to": 1}, "Before restoring a backup", None),
    ("mismatch", {"reason": "team-testing-handoff", "kind": "full-store-freeze"}, "Full backup", None),
    ("mismatch", {"reason": "for Dana", "kind": "full-store-freeze"}, "Full backup", "for Dana"),
])
def test_older_and_automatic_backups_are_named_in_current_words(store, phase, config, name, note):
    state = load_state(store)
    record_checkpoint(state, phase, config=config, counts={}, now="2026-12-27T04:30:35+00:00", version=1,
                      note="Complete current-store checkpoint created from the Web interface.")
    snapshot_store(store, phase, 1)
    save_state(state, store)
    [row] = saved.list_backups(store)
    assert (row["name"], row["note"]) == (name, note)
    assert row["automatic"] == (config.get("kind") != "full-store-freeze")


def test_a_note_can_be_added_later(store):
    key = saved.save_backup(store, name="One")["key"]
    before = _files(checkpoint_dir(store, *saved.parse_key(key)))
    saved.describe_backup(store, key, note="before the corrections")
    [row] = saved.list_backups(store)
    assert (row["name"], row["note"]) == ("One", "before the corrections")
    assert _files(checkpoint_dir(store, *saved.parse_key(key))) == before
    for bad in ("dashboard.9", "../x.1", "nonsense"):
        with pytest.raises(saved.SavedError):
            saved.describe_backup(store, bad, note="x")


def test_restoring_saves_what_is_there_first(store):
    key = saved.save_backup(store, name="Good")["key"]
    (store / "claims" / "c_1.json").unlink()
    (store / "new.txt").write_text("later", encoding="utf-8")
    state = load_state(store)
    state.spend_usd["extract"] = 4.5
    save_state(state, store)
    result = saved.restore_backup(store, key)
    assert (store / "claims" / "c_1.json").is_file() and not (store / "new.txt").exists()
    rows = {row["name"]: row for row in saved.list_backups(store)}
    assert set(rows) == {"Good", "Before restoring “Good”"}
    safety = rows["Before restoring “Good”"]
    assert safety["automatic"] and safety["findings"] == 1 and result["safety"] == safety["name"]
    assert load_state(store).spend_usd["extract"] == 4.5             # money spent stays spent
    saved.restore_backup(store, safety["key"])
    assert (store / "new.txt").read_text() == "later"
    assert "Before undoing a restore" in {row["name"] for row in saved.list_backups(store)}


def test_a_restore_that_fails_leaves_the_project_as_it_was(store, monkeypatch):
    key = saved.save_backup(store, name="Good")["key"]
    (store / "claims" / "c_1.json").unlink()
    before = _files(store)
    real = checkpoint_dir(store, *saved.parse_key(key)).__class__.rename
    calls = []

    def fails_late(self, target):
        calls.append(self)
        if len(calls) == 6:
            raise OSError("disk trouble")
        return real(self, target)
    monkeypatch.setattr(type(store), "rename", fails_late)
    with pytest.raises(OSError):
        restore_checkpoint(store, *saved.parse_key(key))
    monkeypatch.undo()
    assert _files(store) == before
    assert not list((store / "_checkpoints").glob(".re*"))


def test_a_copy_that_fails_leaves_no_half_backup(store, monkeypatch):
    import shutil

    def half(src, dst, **kw):
        dst.mkdir()
        (dst / "state.json").write_text("{}")
        raise OSError("full")
    monkeypatch.setattr(shutil, "copytree", half)
    with pytest.raises(OSError):
        saved.save_backup(store, name="x")
    monkeypatch.undo()
    assert saved.list_backups(store) == [] and load_state(store).checkpoints == []
    assert not list((store / "_checkpoints").rglob("state.json"))


def test_a_backup_is_not_started_without_room_for_it(store, monkeypatch):
    import shutil
    from collections import namedtuple
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: usage(10, 10, 100))
    with pytest.raises(saved.SavedError, match="Not enough free space"):
        saved.save_backup(store, name="x")


def test_deleting_a_backup_removes_only_it(store):
    first = saved.save_backup(store, name="One")["key"]
    second = saved.save_backup(store, name="Two")["key"]
    live = _files(store)
    saved.delete_backup(store, second)
    assert [row["key"] for row in saved.list_backups(store)] == [first]
    now = _files(store)
    live.pop("state.json"), now.pop("state.json")
    assert now == live
    with pytest.raises(saved.SavedError):
        saved.delete_backup(store, second)


def test_sharing_makes_one_named_file_and_leaves_the_project_alone(store, tmp_path):
    before = _files(store)
    steps = []
    made = saved.share_project(store, tmp_path / "out", name="Trial round 1", on_progress=steps.append)
    assert _files(store) == before and not list((store / "_checkpoints").glob("*"))
    path = tmp_path / "out" / "Trial-round-1.lecp.zip"
    assert made["path"] == str(path) and path.is_file() and steps[0]["i"] == 0
    [row] = saved.list_packages(tmp_path / "out")
    assert (row["name"], row["findings"], row["studies"]) == ("Trial round 1", 2, 2)
    assert row["store"] == "source" and row["has_dashboard"] and row["bytes"] == path.stat().st_size
    assert row["sha256"] == made["sha256"]
    # The same name again does not overwrite the first file.
    again = saved.share_project(store, tmp_path / "out", name="Trial round 1")
    assert again["path"].endswith("Trial-round-1-2.lecp.zip")
    target = tmp_path / "colleague"
    report = import_checkpoint_bundle(path, target, project_name="Copy")
    assert report.imported and report.inspection.next_stage == "refresh"
    assert [i.code for i in report.inspection.issues] == []
    assert (target / "dashboard.html").is_file()


def test_file_names(store):
    day = datetime(2026, 12, 7, 15, tzinfo=timezone.utc)
    assert saved.package_filename("glp-1 · Dec 7, 2026", day) == "glp-1-2026-12-07.lecp.zip"
    assert saved.package_filename("García-Vega / ../x", day) == "Garcia-Vega-..-x.lecp.zip"
    assert saved.package_filename("项目", day) == "project-2026-12-07.lecp.zip"


def test_sharing_needs_grouped_findings(store, tmp_path):
    (store / "synthesis" / "synthesis.json").unlink()
    with pytest.raises(saved.SavedError, match="Group by question"):
        saved.share_project(store, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_nothing_a_recipient_reads_names_an_old_step(store, tmp_path):
    made = saved.share_project(store, tmp_path / "out", name="P")
    with zipfile.ZipFile(made["path"]) as archive:
        text = next(archive.read(n).decode() for n in archive.namelist() if n.endswith("-instruction.md"))
    for old in ("ormalize", "anonicalize", "ismatch", "Completion Gate"):
        assert old not in text
    assert "Dashboard" in text and "Open a shared project" in text


def test_an_older_snapshot_never_sends_anyone_to_normalize(store, tmp_path):
    (store / "synthesis" / "synthesis.json").unlink()
    snapshot_store(store, "mismatch", 1)
    inspection = inspect_checkpoint(store, "mismatch", 1)
    assert inspection.next_stage == "code"
    assert not any("ormaliz" in i.message + i.code for i in inspection.issues)


def test_an_older_package_is_read_with_the_current_steps(store, tmp_path):
    from living_evidence.tools.state.bundle import export_checkpoint
    from living_evidence.tools.state.importer import inspect_checkpoint_bundle
    (store / "synthesis" / "synthesis.json").unlink()
    snapshot_store(store, "normalize", 1)
    path = export_checkpoint(store, "normalize", 1, output=tmp_path / "old.lecp.zip").bundle_path
    rewritten = tmp_path / "older.lecp.zip"
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(rewritten, "w") as dst:
        for name in src.namelist():
            data = src.read(name)
            if name == "manifest.json":
                manifest = json.loads(data)
                manifest.pop("title", None)
                manifest.update(next_stage="normalize", downstream_ready=False,
                                validation_issue_codes=["normalization_gate_incomplete"])
                data = json.dumps(manifest)
            dst.writestr(name, data)
    inspection = inspect_checkpoint_bundle(rewritten, tmp_path / "new")
    assert inspection.compatible and inspection.next_stage == "code" and inspection.downstream_ready
    [row] = [r for r in saved.list_packages(tmp_path) if r["file"] == "older.lecp.zip"]
    assert row["name"] == "GLP-1 and cancer" and not row["has_dashboard"]


def test_a_file_that_is_not_a_package_is_listed_and_does_not_break_the_list(tmp_path):
    (tmp_path / "bad.lecp.zip").write_bytes(b"no")
    [row] = saved.list_packages(tmp_path)
    assert row["unreadable"] and row["name"] == "bad.lecp.zip"


def test_from_the_command_line(store, tmp_path, capsys):
    def run(*args):
        code = main([args[0], "--store", str(store), *args[1:]])
        return code, json.loads(capsys.readouterr().out)
    capsys.readouterr()
    code, made = run("backup", "--name", "One", "--note", "n")
    assert code == 0 and made["name"] == "One"
    assert run("backup", "--edit", made["key"], "--note", "better")[0] == 0
    rows = run("backup", "--list")[1]
    assert [(r["name"], r["note"]) for r in rows] == [("One", "better")]
    assert run("backup", "--edit", "dashboard.7", "--note", "x")[0] == 1
    code, shared = run("share", "--name", "P", "--output", str(tmp_path / "out"))
    assert code == 0 and shared["path"].endswith("P.lecp.zip")
