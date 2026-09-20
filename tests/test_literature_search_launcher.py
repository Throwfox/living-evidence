"""Offline tests for the literature-search invocation layer: resolving where
the skill lives, mapping a ledger Protocol into its prefill shape, and
building the protocol-ui/protocol-save subprocess commands (fake runner, no
real subprocess)."""
import sys
from pathlib import Path

from living_evidence.tools.intent.literature_search import (
    ledger_protocol_to_prefill_dict, resolve_literature_search_home,
    run_protocol_draft_criteria, run_protocol_draft_picos, run_protocol_draft_queries,
    run_protocol_narrow, run_protocol_save, run_protocol_ui,
)
from living_evidence.tools.state.ledger import Picos, Protocol


# --- resolve_literature_search_home -----------------------------------------

def test_env_var_takes_priority_over_config(tmp_path):
    home = resolve_literature_search_home(
        {"literature_search_home": "./skills/literature-search"},
        tmp_path / "config.json",
        env={"LITERATURE_SEARCH_HOME": str(tmp_path / "lit-search")},
    )
    assert home == tmp_path / "lit-search"


def test_relative_config_value_anchored_to_config_files_dir(tmp_path):
    home = resolve_literature_search_home(
        {"literature_search_home": "./skills/literature-search"},
        tmp_path / "config.json",
        env={},
    )
    assert home == tmp_path / "skills" / "literature-search"


def test_absolute_config_value_returned_as_is(tmp_path):
    home = resolve_literature_search_home(
        {"literature_search_home": str(tmp_path / "lit-search")},
        tmp_path / "config.json",
        env={},
    )
    assert home == tmp_path / "lit-search"


def test_no_env_no_config_value_returns_none(tmp_path):
    assert resolve_literature_search_home({}, tmp_path / "config.json", env={}) is None


# --- ledger_protocol_to_prefill_dict -----------------------------------------

def test_maps_ledger_protocol_fields_into_lit_search_shape():
    protocol = Protocol(
        research_question="Does drug X affect outcome Y?",
        picos=Picos(population="adults with condition Z", intervention="drug X",
                    comparator="placebo", outcome="outcome Y", study_design="RCT"),
        inclusion=["rule 1"], exclusion=["exclusion 1"], scope_string="scope paragraph",
    )
    prefill = ledger_protocol_to_prefill_dict(protocol)
    assert prefill == {
        "research_objective": "Does drug X affect outcome Y?",
        "population": "adults with condition Z",
        "intervention": "drug X",
        "comparator": "placebo",
        "outcome": "outcome Y",
        "study_design": ["RCT"],   # multi-select in the form; one string in the ledger
        "data_source_type": [],
        "study_year_period": "",
        "study_type": "",
        "inclusion": ["rule 1"],
        "exclusion": ["exclusion 1"],
        "scope_string": "scope paragraph",
    }


def test_none_picos_fields_map_to_empty_string_not_none():
    protocol = Protocol(research_question="Q", picos=Picos(), scope_string="s")
    prefill = ledger_protocol_to_prefill_dict(protocol)
    assert prefill["population"] == "" and prefill["study_design"] == []


# --- run_protocol_ui ----------------------------------------------------------

class _RecordingRunner:
    def __init__(self):
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append(argv)

        class _Result:
            returncode = 0
            stdout = ""
            stderr = ""
        return _Result()


def test_run_protocol_ui_builds_minimal_command():
    runner = _RecordingRunner()
    run_protocol_ui(Path("/repo/skills/literature-search"), slug="demo",
                     output_dir=Path("/repo/stores/demo"), mode="structured-backend", runner=runner)
    assert runner.calls == [[
        sys.executable, str(Path("/repo/skills/literature-search/scripts/cli.py")),
        "protocol-ui", "--slug", "demo", "--output-dir", str(Path("/repo/stores/demo")),
        "--mode", "structured-backend",
    ]]


def test_run_protocol_ui_includes_prefill_and_shell_brand_when_given():
    runner = _RecordingRunner()
    run_protocol_ui(Path("/repo/skills/literature-search"), slug="demo",
                     output_dir=Path("/repo/stores/demo"), mode="structured-backend",
                     prefill_path=Path("/tmp/prefill.json"), shell_brand="Living Evidence",
                     runner=runner)
    argv = runner.calls[0]
    assert "--prefill" in argv and argv[argv.index("--prefill") + 1] == str(Path("/tmp/prefill.json"))
    assert "--shell-brand" in argv and argv[argv.index("--shell-brand") + 1] == "Living Evidence"


def test_run_protocol_ui_includes_narrow_result_when_given():
    runner = _RecordingRunner()
    run_protocol_ui(Path("/repo/skills/literature-search"), slug="demo",
                     output_dir=Path("/repo/stores/demo"), mode="structured-backend",
                     narrow_result_path=Path("/tmp/narrow.json"), runner=runner)
    argv = runner.calls[0]
    assert "--narrow-result" in argv
    assert argv[argv.index("--narrow-result") + 1] == str(Path("/tmp/narrow.json"))


def test_run_protocol_ui_includes_term_expansion_when_given():
    runner = _RecordingRunner()
    run_protocol_ui(Path("/repo/skills/literature-search"), slug="demo",
                     output_dir=Path("/repo/stores/demo"), mode="structured-backend",
                     term_expansion_path=Path("/tmp/terms.json"), runner=runner)
    argv = runner.calls[0]
    assert "--term-expansion" in argv
    assert argv[argv.index("--term-expansion") + 1] == str(Path("/tmp/terms.json"))


# --- run_protocol_save --------------------------------------------------------

def test_run_protocol_save_builds_minimal_command():
    runner = _RecordingRunner()
    run_protocol_save(Path("/repo/skills/literature-search"), input_path=Path("/tmp/protocol-demo.json"),
                       slug="demo", output_dir=Path("/repo/stores/demo"), mode="structured-backend",
                       runner=runner)
    assert runner.calls == [[
        sys.executable, str(Path("/repo/skills/literature-search/scripts/cli.py")),
        "protocol-save", "--input", str(Path("/tmp/protocol-demo.json")), "--slug", "demo",
        "--output-dir", str(Path("/repo/stores/demo")), "--mode", "structured-backend",
    ]]


def test_run_protocol_save_includes_research_question_override_when_given():
    runner = _RecordingRunner()
    run_protocol_save(Path("/repo/skills/literature-search"), input_path=Path("/tmp/protocol-demo.json"),
                       slug="demo", output_dir=Path("/repo/stores/demo"), mode="structured-backend",
                       research_question="Overridden question?", runner=runner)
    argv = runner.calls[0]
    assert "--research-question" in argv
    assert argv[argv.index("--research-question") + 1] == "Overridden question?"


# --- run_protocol_narrow -------------------------------------------------------

def test_run_protocol_narrow_builds_minimal_command():
    runner = _RecordingRunner()
    run_protocol_narrow(Path("/repo/skills/literature-search"), input_path=Path("/tmp/protocol.json"),
                        output_path=Path("/tmp/narrow.json"), api_key="k", model="m", runner=runner)
    assert runner.calls == [[
        sys.executable, str(Path("/repo/skills/literature-search/scripts/cli.py")),
        "protocol-narrow", "--input", str(Path("/tmp/protocol.json")), "--output", str(Path("/tmp/narrow.json")),
        "--api-key", "k", "--model", "m",
    ]]


def test_run_protocol_narrow_includes_field_and_existing_when_given():
    runner = _RecordingRunner()
    run_protocol_narrow(Path("/repo/skills/literature-search"), input_path=Path("/tmp/protocol.json"),
                        output_path=Path("/tmp/narrow.json"), api_key="k", model="m",
                        field="population", existing_path=Path("/tmp/prior.json"), runner=runner)
    argv = runner.calls[0]
    assert "--field" in argv and argv[argv.index("--field") + 1] == "population"
    assert "--existing" in argv and argv[argv.index("--existing") + 1] == str(Path("/tmp/prior.json"))


# --- run_protocol_draft_criteria ------------------------------------------------

def test_run_protocol_draft_criteria_builds_minimal_command():
    runner = _RecordingRunner()
    run_protocol_draft_criteria(Path("/repo/skills/literature-search"), input_path=Path("/tmp/protocol.json"),
                                output_path=Path("/tmp/draft.json"), api_key="k", model="m", runner=runner)
    assert runner.calls == [[
        sys.executable, str(Path("/repo/skills/literature-search/scripts/cli.py")),
        "protocol-draft", "--input", str(Path("/tmp/protocol.json")), "--output", str(Path("/tmp/draft.json")),
        "--api-key", "k", "--model", "m",
    ]]


# --- run_protocol_draft_picos ---------------------------------------------------

def test_run_protocol_draft_picos_builds_minimal_command():
    runner = _RecordingRunner()
    run_protocol_draft_picos(Path("/repo/skills/literature-search"), input_path=Path("/tmp/protocol.json"),
                             output_path=Path("/tmp/draft.json"), api_key="k", model="m", runner=runner)
    assert runner.calls == [[
        sys.executable, str(Path("/repo/skills/literature-search/scripts/cli.py")),
        "protocol-draft-picos", "--input", str(Path("/tmp/protocol.json")), "--output", str(Path("/tmp/draft.json")),
        "--api-key", "k", "--model", "m",
    ]]


# --- run_protocol_draft_queries --------------------------------------------------

def test_run_protocol_draft_queries_builds_minimal_command():
    runner = _RecordingRunner()
    run_protocol_draft_queries(Path("/repo/skills/literature-search"), input_path=Path("/tmp/protocol.json"),
                               output_path=Path("/tmp/terms.json"), api_key="k", model="m", runner=runner)
    assert runner.calls == [[
        sys.executable, str(Path("/repo/skills/literature-search/scripts/cli.py")),
        "protocol-draft-queries", "--input", str(Path("/tmp/protocol.json")), "--output", str(Path("/tmp/terms.json")),
        "--api-key", "k", "--model", "m",
    ]]
