"""What was read from a file is reused only while the file is unchanged."""
import os
import time

from living_evidence.tools.file_memory import project_signature, remembered


def _reader(calls):
    def read(path):
        calls.append(path)
        return path.read_text(encoding="utf-8")
    return read


def test_an_unchanged_file_is_read_once(tmp_path, monkeypatch):
    monkeypatch.setattr("living_evidence.tools.file_memory.SETTLED_NS", 0)
    path, calls = tmp_path / "a.json", []
    path.write_text("one", encoding="utf-8")
    read = _reader(calls)
    assert [remembered(path, read, "t1") for _ in range(3)] == ["one"] * 3
    assert len(calls) == 1


def test_a_changed_file_is_read_again_even_with_its_old_time_and_size(tmp_path, monkeypatch):
    monkeypatch.setattr("living_evidence.tools.file_memory.SETTLED_NS", 0)
    path, calls = tmp_path / "a.json", []
    path.write_text("one", encoding="utf-8")
    before = path.stat()
    read = _reader(calls)
    assert remembered(path, read, "t2") == "one"
    time.sleep(0.02)
    path.write_text("two", encoding="utf-8")
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert remembered(path, read, "t2") == "two"


def test_a_file_written_a_moment_ago_is_not_remembered(tmp_path, monkeypatch):
    # Two writes inside one tick of the disk's clock would look like one.
    monkeypatch.setattr("living_evidence.tools.file_memory.SETTLED_NS", 10**12)
    path, calls = tmp_path / "a.json", []
    path.write_text("one", encoding="utf-8")
    read = _reader(calls)
    remembered(path, read, "t3"), remembered(path, read, "t3")
    assert len(calls) == 2


def test_a_missing_file_raises_as_reading_it_does(tmp_path):
    import pytest
    with pytest.raises(FileNotFoundError):
        remembered(tmp_path / "none.json", _reader([]), "t4")


def test_the_project_signature_moves_with_any_file_but_not_with_backups_or_progress(tmp_path):
    (tmp_path / "claims").mkdir()
    (tmp_path / "claims" / "c_1.json").write_text("1", encoding="utf-8")
    first = project_signature(tmp_path)
    assert project_signature(tmp_path).key == first.key
    (tmp_path / "_checkpoints").mkdir()
    (tmp_path / "_checkpoints" / "x.json").write_text("1", encoding="utf-8")
    (tmp_path / ".progress.json").write_text("1", encoding="utf-8")
    assert project_signature(tmp_path).key == first.key
    time.sleep(0.02)
    (tmp_path / "claims" / "c_1.json").write_text("2", encoding="utf-8")
    second = project_signature(tmp_path)
    assert second.key != first.key
    (tmp_path / "claims" / "c_1.json").unlink()
    assert project_signature(tmp_path).key not in (first.key, second.key)
    (tmp_path / "_audit" / "runs").mkdir(parents=True)
    plain, audited = project_signature(tmp_path).key, project_signature(tmp_path, audit=True).key
    (tmp_path / "_audit" / "runs" / "r.json").write_text("1", encoding="utf-8")
    assert project_signature(tmp_path).key == plain
    assert project_signature(tmp_path, audit=True).key != audited
