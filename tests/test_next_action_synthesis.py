"""After extraction, `status` points along the steps to the dashboard, from what the store holds."""
import json

from living_evidence.tools.schema.cli import main
from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import (
    PhaseState, PhaseStatus, Picos, Protocol, next_action, set_protocol,
)
from tests.webapp.test_pipeline_steps import _store as _built


def _next(store):
    return next_action(load_state(store), store_dir=store)


def _store(tmp_path):
    """Findings with current codes and labels, and every abstract checked."""
    store = _built(tmp_path)
    studies = {json.loads(path.read_text(encoding="utf-8"))["study_id"]
               for path in (store / "claims").glob("*.json")}
    (store / "fidelity").mkdir()
    (store / "fidelity" / "map.json").write_text(json.dumps(
        {"studies": [{"study_id": study} for study in sorted(studies)]}), encoding="utf-8")
    return store


def _empty(store, folder):
    for path in (store / folder).glob("*.json"):
        path.unlink()


def test_findings_without_standard_terms_are_standardized_next(tmp_path):
    store = _store(tmp_path)
    _empty(store, "standard_codes")
    assert "`standardize-terms`" in _next(store) and "--dry-run" in _next(store)


def test_findings_with_standard_terms_are_classified_next(tmp_path):
    store = _store(tmp_path)
    _empty(store, "estimate_labels")
    assert "`classify-estimates`" in _next(store)


def test_classified_findings_are_grouped_next_and_then_shown(tmp_path):
    from living_evidence.tools.dashboard.build import build_dashboard
    from living_evidence.tools.synthesis.profile import load_profile
    from living_evidence.tools.synthesis.synthesize import run_synthesis
    from tests.test_synthesis_run import VOCAB
    store = _store(tmp_path)
    assert "`group-by-question`" in _next(store)
    run_synthesis(store, load_profile(), VOCAB)
    assert "`dashboard`" in _next(store) and "grouped" in _next(store)
    build_dashboard(store)
    assert "up to date" in _next(store)


def test_an_extraction_that_found_nothing_is_said_so(tmp_path, capsys):
    store = tmp_path / "store"
    assert main(["init", str(store), "--query", "q"]) == 0
    state = load_state(store)
    set_protocol(state, Protocol(research_question="rq", picos=Picos(), scope_string="scope"),
                 now="2026-12-01")
    for phase in ("find", "extract"):
        state.phases[phase] = PhaseState(status=PhaseStatus.done, last_run="2026-12-01")
    save_state(state, store)
    assert "no findings" in _next(store) and "`extract`" in _next(store)


def test_status_command_gives_the_same_advice(tmp_path, capsys):
    store = _store(tmp_path)
    _empty(store, "standard_codes")
    assert main(["status", "--store", str(store), "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["next_action"] == _next(store)


def test_without_a_store_to_look_at_the_older_advice_stands(tmp_path):
    assert "standardize-terms" not in next_action(load_state(_store(tmp_path)))
