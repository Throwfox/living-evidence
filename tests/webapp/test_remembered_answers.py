"""Answers a page needs are worked out once, and again as soon as a file changes."""
import threading
import time

import pytest

from living_evidence.webapp import answers


@pytest.fixture(autouse=True)
def _settled(monkeypatch):
    monkeypatch.setattr("living_evidence.tools.file_memory.SETTLED_NS", 0)


def test_an_answer_is_kept_until_a_file_changes(tmp_path):
    (tmp_path / "a.json").write_text("1", encoding="utf-8")
    calls = []

    def work():
        calls.append(1)
        return (tmp_path / "a.json").read_text(encoding="utf-8")
    assert [answers.answer(tmp_path, "x", work) for _ in range(3)] == ["1"] * 3
    assert len(calls) == 1
    time.sleep(0.02)
    (tmp_path / "a.json").write_text("2", encoding="utf-8")
    assert answers.answer(tmp_path, "x", work) == "2"


def test_other_settings_are_another_question(tmp_path):
    assert answers.answer(tmp_path, "x", lambda: "a", depends_on=("m1",)) == "a"
    assert answers.answer(tmp_path, "x", lambda: "b", depends_on=("m2",)) == "b"


def test_a_change_while_working_is_not_missed(tmp_path):
    path = tmp_path / "a.json"
    path.write_text("1", encoding="utf-8")

    def work():
        seen = path.read_text(encoding="utf-8")
        time.sleep(0.02)
        path.write_text("2", encoding="utf-8")      # changed after it was read
        return seen
    assert answers.answer(tmp_path, "x", work) == "1"
    assert answers.answer(tmp_path, "x", lambda: path.read_text(encoding="utf-8")) == "2"


def test_one_page_looks_at_the_files_once_and_the_next_page_looks_again(tmp_path, monkeypatch):
    looks, plain = [], answers.project_signature
    monkeypatch.setattr(answers, "project_signature", lambda *a, **k: looks.append(a) or plain(*a, **k))
    path = tmp_path / "a.json"
    path.write_text("1", encoding="utf-8")

    def page():
        with answers.one_look():
            return [answers.answer(tmp_path, name, lambda: path.read_text(encoding="utf-8")) for name in "xyz"]
    assert page() == ["1"] * 3 and len(looks) == 1
    time.sleep(0.02)
    path.write_text("2", encoding="utf-8")
    assert page() == ["2"] * 3 and len(looks) == 2


def test_a_change_during_a_page_is_seen_by_the_next_one(tmp_path):
    path = tmp_path / "a.json"
    path.write_text("1", encoding="utf-8")
    with answers.one_look():
        answers.answer(tmp_path, "x", lambda: None)
        time.sleep(0.02)
        path.write_text("2", encoding="utf-8")
        answers.answer(tmp_path, "y", lambda: path.read_text(encoding="utf-8"))
        time.sleep(0.02)
        path.write_text("3", encoding="utf-8")
    assert answers.answer(tmp_path, "y", lambda: path.read_text(encoding="utf-8")) == "3"


def test_a_failure_is_not_kept(tmp_path):
    with pytest.raises(ValueError):
        answers.answer(tmp_path, "x", lambda: int("no"))
    assert answers.answer(tmp_path, "x", lambda: 1) == 1


def test_requests_at_the_same_time_share_one_piece_of_work(tmp_path):
    calls, got = [], []

    def work():
        calls.append(1)
        time.sleep(0.1)
        return "done"
    threads = [threading.Thread(target=lambda: got.append(answers.answer(tmp_path, "x", work)))
               for _ in range(4)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert got == ["done"] * 4 and len(calls) == 1
