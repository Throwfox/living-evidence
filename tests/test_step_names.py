"""The four renamed steps: new command names, the old ones still working, and
nothing that existing stores depend on renamed."""
import json

import pytest

from living_evidence.tools.schema.cli import main
from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import (
    PhaseState, PhaseStatus, Picos, Protocol, next_action, set_protocol,
)
from living_evidence.tools.step_names import CHECK, NAMES, command_name, internal_key
from tests.test_cli_label import CALL_COST, _config, model_api, project  # noqa: F401
from tests.test_completeness_check import needs_a_model

RENAMED = {"fidelity": "completeness-check", "code": "standardize-terms",
           "label": "classify-estimates", "synthesize": "group-by-question"}


def test_each_step_has_the_agreed_name_and_description():
    assert {key: (name.title, name.description) for key, name in NAMES.items()} == {
        "code": ("Standardize terms",
                 "Map populations, drugs and outcomes to SNOMED CT, RxNorm and ATC."),
        "label": ("Classify estimates",
                  "Record each estimate's analysis type, adjustment and direction."),
        "synthesize": ("Group by question",
                       "Group findings into clinical questions and pick one estimate per study. "
                       "Nothing is pooled."),
    }
    assert {key: command_name(key) for key in RENAMED} == RENAMED


def test_the_check_is_part_of_extract_and_keeps_its_commands():
    from living_evidence.tools.step_names import current_step
    assert "fidelity" not in NAMES and CHECK.title == "Check against the abstracts"
    assert internal_key("completeness-check") == internal_key("abstract-check") == internal_key("fidelity") == "fidelity"
    assert current_step("fidelity") == "code"                     # what an older bundle names as the next step


def test_names_that_were_not_changed_pass_through():
    assert command_name("extract") == internal_key("extract") == "extract"
    assert command_name(None) is None and internal_key(None) is None


def test_help_lists_the_new_names_with_the_old_ones_beside_them(capsys):
    with pytest.raises(SystemExit):
        main(["--help"])
    text = capsys.readouterr().out
    for old, new in RENAMED.items():
        names = "abstract-check, fidelity" if old == "fidelity" else old          # renamed twice
        assert f"{new} ({names})" in text
    flat = " ".join(text.split())
    assert all(name.description in flat for name in NAMES.values())


@pytest.mark.parametrize("old", RENAMED)
def test_the_old_and_new_commands_take_the_same_options(old, capsys):
    texts = []
    for name in (old, RENAMED[old]):
        with pytest.raises(SystemExit) as stop:
            main([name, "--help"])
        assert stop.value.code == 0
        texts.append(capsys.readouterr().out)
    # Usage names the command as typed; from the options on they are the same text.
    assert texts[0].split("options:")[1] == texts[1].split("options:")[1]


def test_both_names_do_the_same_and_spend_adds_up_under_one_key(tmp_path, project, model_api, capsys):  # noqa: F811
    cfg = _config(tmp_path, openrouter_api_key="sk-test")
    plans = []
    for name in ("label", "classify-estimates"):
        assert main([name, "--store", str(project), "--config", cfg, "--dry-run"]) == 0
        plans.append(json.loads(capsys.readouterr().out))
    assert plans[0] == plans[1] and plans[0]["to_label"] == 1
    state = load_state(project)
    state.spend_usd = {"label": 1.0}                 # spent before the rename
    save_state(state, project)
    assert main(["classify-estimates", "--store", str(project), "--config", cfg]) == 0
    shown = capsys.readouterr()
    assert load_state(project).spend_usd == {"label": pytest.approx(1.0 + 2 * CALL_COST)}
    assert (project / "estimate_labels" / "c_1.json").is_file()       # the folder keeps its name
    assert "settings for classify-estimates:" in shown.err
    assert "(classify-estimates, 2 model calls)" in shown.err


@pytest.mark.parametrize("name", ["completeness-check", "abstract-check", "fidelity"])
def test_the_completeness_check_has_a_free_dry_run_under_each_name(tmp_path, project, model_api, capsys, name):  # noqa: F811
    cfg = _config(tmp_path)                                                  # no key needed
    needs_a_model(project)
    before = (project / "state.json").read_bytes()
    assert main([name, "--store", str(project), "--config", cfg, "--dry-run"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["dry_run"] is True and plan["calls"] == 1 and 0 < plan["expected"] <= plan["high"]
    assert model_api == [] and not (project / "fidelity").exists()
    assert (project / "state.json").read_bytes() == before


def _extracted(store):
    state = load_state(store)
    set_protocol(state, Protocol(research_question="rq", picos=Picos(), scope_string="s"),
                 now="2026-12-01")
    for phase in ("find", "extract"):
        state.phases[phase] = PhaseState(status=PhaseStatus.done, last_run="2026-12-01")
    save_state(state, store)
    return state


def _checked(store, *studies):
    (store / "fidelity").mkdir(exist_ok=True)
    (store / "fidelity" / "map.json").write_text(json.dumps(
        {"studies": [{"study_id": study, "verdict": "supported"} for study in studies]}))


def test_after_extract_status_recommends_standardize_terms(project):  # noqa: F811
    """Whether the abstracts were checked changes nothing: that is part of Extract."""
    state = _extracted(project)
    advice = next_action(state, store_dir=project)
    assert "`standardize-terms`" in advice and "--dry-run" in advice and "completeness-check" not in advice
    _checked(project, "s_1")
    assert next_action(state, store_dir=project) == advice


def test_status_and_the_web_app_recommend_the_same_step(project):  # noqa: F811
    from living_evidence.webapp import pipeline
    state = _extracted(project)
    _checked(project, "s_1")
    # Codes made for another finding: the folder exists, this finding's work does not.
    (project / "standard_codes").mkdir()
    (project / "standard_codes" / "c_other.json").write_text("{}")
    key = pipeline.next_step(project, state)
    assert key == "code"
    assert f"`{command_name(key)}`" in next_action(state, store_dir=project)


def test_text_status_uses_the_new_names_and_keeps_the_ledger_ones(project, capsys):  # noqa: F811
    _extracted(project)
    assert main(["status", "--store", str(project), "--format", "text"]) == 0
    text = capsys.readouterr().out
    assert "completeness-check" not in text and "fidelity" not in text
    assert "standardize-terms (normalize): pending" in text
    assert "group-by-question (aggregate): pending" in text
    assert main(["status", "--store", str(project)]) == 0
    phases = json.loads(capsys.readouterr().out)["phases"]
    assert {"fidelity", "normalize", "aggregate"} <= set(phases)      # scripts read these


def test_text_status_says_how_the_abstracts_compare(project, capsys):  # noqa: F811
    from living_evidence.tools.fidelity.judge import FakeFidelityJudge
    from living_evidence.tools.fidelity.run import run_fidelity
    _extracted(project)
    assert main(["status", "--store", str(project), "--format", "text"]) == 0
    assert "abstracts:" not in capsys.readouterr().out
    needs_a_model(project)
    run_fidelity(project, FakeFidelityJudge())
    assert main(["status", "--store", str(project), "--format", "text"]) == 0
    assert "abstracts: 0 of 1 numeric results have a matching finding" in capsys.readouterr().out


def test_a_phase_the_older_command_ran_keeps_its_name(project, capsys):  # noqa: F811
    state = _extracted(project)
    state.phases["normalize"] = PhaseState(status=PhaseStatus.done, last_run="2026-10-01",
                                           counts={"claims_coded": 1})
    save_state(state, project)
    (project / "normalization-completion.json").write_text("{}")
    main(["status", "--store", str(project), "--format", "text"])
    text = capsys.readouterr().out
    assert "  normalize: done" in text and "standardize-terms (normalize)" not in text


def test_the_question_refinement_model_is_models_intent_and_the_old_name_works(tmp_path):
    from living_evidence.tools.config import config_warnings
    from living_evidence.tools.effective_settings import effective_settings
    from living_evidence.tools.schema.steps import refine_model
    assert refine_model({"models": {"intent": "a/new"}}) == "a/new"
    assert refine_model({"models": {"classify": "a/old"}}) == "a/old"
    assert refine_model({"models": {"intent": "a/new", "classify": "a/old"}}) == "a/new"
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"models": {"classify": "a/old"}}))
    assert config_warnings(path) == []
    assert effective_settings("intent-refine", {"models": {"classify": "a/old"}}) == [
        ("question-refinement model", "a/old (OpenRouter)")]


def test_the_example_config_uses_the_new_setting_name():
    from pathlib import Path
    example = json.loads((Path(__file__).parents[1] / "config.example.json").read_text())
    assert "intent" in example["models"] and "classify" not in example["models"]
