"""After extraction, `status` points along the synthesis path: code, label, synthesize, dashboard."""
import json

from living_evidence.tools.schema.cli import main
from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import (
    PhaseState, PhaseStatus, Picos, Protocol, next_action, set_protocol,
)


def _store(tmp_path, capsys):
    store = tmp_path / "store"
    assert main(["init", str(store), "--query", "q"]) == 0
    state = load_state(store)
    set_protocol(state, Protocol(research_question="rq", picos=Picos(), scope_string="scope"),
                 now="2026-12-01")
    for phase in ("find", "extract"):
        state.phases[phase] = PhaseState(status=PhaseStatus.done, last_run="2026-12-01")
    save_state(state, store)
    capsys.readouterr()
    return store


def _next(store):
    return next_action(load_state(store), store_dir=store)


def test_extracted_findings_are_coded_next(tmp_path, capsys):
    store = _store(tmp_path, capsys)
    action = _next(store)
    assert "`code`" in action and "--dry-run" in action


def test_coded_findings_are_labelled_next(tmp_path, capsys):
    store = _store(tmp_path, capsys)
    (store / "standard_codes").mkdir()
    (store / "standard_codes" / "c_1.json").write_text("{}", encoding="utf-8")
    assert "`label`" in _next(store)


def test_labelled_findings_are_synthesized_next(tmp_path, capsys):
    store = _store(tmp_path, capsys)
    for folder in ("standard_codes", "estimate_labels"):
        (store / folder).mkdir()
        (store / folder / "c_1.json").write_text("{}", encoding="utf-8")
    assert "`synthesize`" in _next(store)


def test_a_synthesis_is_shown_with_the_dashboard(tmp_path, capsys):
    store = _store(tmp_path, capsys)
    for folder in ("standard_codes", "estimate_labels", "synthesis"):
        (store / folder).mkdir()
    (store / "standard_codes" / "c_1.json").write_text("{}", encoding="utf-8")
    (store / "estimate_labels" / "c_1.json").write_text("{}", encoding="utf-8")
    (store / "synthesis" / "synthesis.json").write_text("{}", encoding="utf-8")
    assert "`dashboard`" in _next(store)


def test_status_command_gives_the_same_advice(tmp_path, capsys):
    store = _store(tmp_path, capsys)
    assert main(["status", "--store", str(store), "--format", "json"]) == 0
    assert "`code`" in json.loads(capsys.readouterr().out)["next_action"]


def test_without_a_store_to_look_at_the_older_advice_stands(tmp_path, capsys):
    store = _store(tmp_path, capsys)
    assert "`code`" not in next_action(load_state(store))
