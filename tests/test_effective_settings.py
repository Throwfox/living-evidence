"""A paid run starts by saying which settings it uses."""
import json

import pytest

from living_evidence.tools.effective_settings import effective_settings
from living_evidence.tools.schema.cli import main
from living_evidence.tools.state.io import load_state, save_state


def _text(command, cfg, **kw):
    return "\n".join(f"{name}: {value}" for name, value in effective_settings(command, cfg, **kw))


def test_extraction_shows_configured_and_default_settings():
    text = _text("extract", {"extract": {"extractor_a_model": "x/one", "numeric_claims_only": True}})
    assert "x/one" in text and "google/gemini-3-flash-preview" in text
    assert "anthropic/claude-sonnet-4.6" in text
    assert "numeric findings only: yes" in text
    assert "numeric findings only: no" in _text("extract", {})


def test_screening_shows_the_focus_in_force_and_says_when_it_is_off():
    cfg = {"openrouter_api_key": "k", "design_screen": {"focus": "all"}}
    assert "design focus: all" in _text("find", cfg)
    assert "design focus: rwd" in _text("find", cfg, focus="rwd")       # --focus wins
    assert "design focus: rwd" in _text("find", {"openrouter_api_key": "k"})
    assert "off" in _text("find", {})                                   # no key: nothing screened


def test_an_explicit_tier_list_is_shown_instead_of_the_focus():
    text = _text("find", {"openrouter_api_key": "k",
                          "design_screen": {"focus": "rwd", "excluded_tiers": ["non_research"]}})
    assert "non_research" in text and "rwd" not in text


def test_coding_shows_the_profile_the_project_remembers(tmp_path):
    store = tmp_path / "store"
    main(["init", str(store), "--query", "q"])
    state = load_state(store)
    state.synthesis_profile = "diabetes-drugs-fracture"
    save_state(state, store)
    cfg = {"synthesis": {"profile": "diabetes-drugs-cancer", "code": {"model_a": "x/coder"}}}
    text = _text("code", cfg, store=store)
    assert "diabetes-drugs-fracture" in text and "x/coder" in text
    assert "diabetes-drugs-cancer" in _text("code", cfg)


@pytest.mark.parametrize("command", ["find", "extract", "fidelity", "code", "label",
                                     "read-figures", "refresh", "normalize", "intent-refine",
                                     "remediate-claims"])
def test_every_command_that_can_pay_names_its_models_and_no_key(command):
    text = _text(command, {"openrouter_api_key": "sk-secret"})
    assert "/" in text and "secret" not in text


def test_a_refresh_shows_the_settings_of_every_step_it_runs():
    text = _text("refresh", {"openrouter_api_key": "k"})
    for name in ("design focus", "numeric findings only", "abstract", "grouping profile"):
        assert name in text


def test_the_command_line_prints_them_on_stderr_before_the_run(tmp_path, capsys, monkeypatch):
    from living_evidence.tools.schema import cli
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"synthesis": {"label": {"model_a": "x/labeller"}}}))
    monkeypatch.setattr(cli, "label_step", lambda *a, **kw: {"ran": True})
    main(["label", "--store", str(tmp_path), "--config", str(config)])
    out, err = capsys.readouterr()
    assert json.loads(out)["ran"] is True
    assert "x/labeller" in err


def test_a_free_command_prints_no_model_settings(tmp_path, capsys):
    store = tmp_path / "store"
    main(["init", str(store), "--query", "q"])
    main(["status", "--store", str(store)])
    assert "settings" not in capsys.readouterr().err
