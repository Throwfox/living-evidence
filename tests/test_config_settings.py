"""config.json holds what the code reads: a key nothing reads is reported, and the
settings only the older commands use live in a "legacy" block."""
import json
import re
from pathlib import Path

import pytest

from living_evidence.tools.config import KNOWN_SETTINGS, LEGACY_SETTINGS, config_warnings, load_config

ROOT = Path(__file__).resolve().parents[1]


def _write(tmp_path, cfg):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return path


def test_a_key_nothing_reads_is_reported_with_its_full_name(tmp_path):
    path = _write(tmp_path, {"models": {"extract": "a/b", "classify": "c/d"},
                             "extract": {"chunking": {"max_chars": 1, "size": 2}},
                             "colour": "blue"})
    text = "\n".join(config_warnings(path))
    for name in ("models.extract", "extract.chunking.size", "colour"):
        assert name in text
    assert "models.classify" not in text and "max_chars" not in text


def test_comments_and_known_settings_are_not_reported(tmp_path):
    path = _write(tmp_path, {
        "_comment": "x", "openrouter_api_key": "k",
        "extract": {"_note": "x", "extractor_a_model": "a/b", "numeric_claims_only": True},
        "pricing": {"any/model": {"input_per_mtok": 1, "output_per_mtok": 2}},
        "synthesis": {"profile": "p", "code": {"model_a": "a/b"}}})
    assert config_warnings(path) == []


def test_a_warning_never_shows_a_value(tmp_path):
    path = _write(tmp_path, {"openrouter_key": "sk-secret", "bioportal_api_key": "bp-secret"})
    text = "\n".join(config_warnings(path))
    assert "openrouter_key" in text and "secret" not in text


def test_a_section_that_is_not_an_object_is_reported(tmp_path):
    assert "extract" in "\n".join(config_warnings(_write(tmp_path, {"extract": "a/b"})))


def test_an_absent_or_broken_config_gives_no_warnings(tmp_path):
    assert config_warnings(tmp_path / "absent.json") == []
    (tmp_path / "bad.json").write_text("{", encoding="utf-8")
    assert config_warnings(tmp_path / "bad.json") == []      # the command itself reports this


def test_older_commands_still_find_their_settings_in_the_legacy_block(tmp_path):
    path = _write(tmp_path, {"legacy": {"llm_backend": "openai", "openai_api_key": "k",
                                        "anthropic_api_key": "REPLACE_ME",
                                        "normalize": {"dual": True}}})
    cfg = load_config(path)
    assert cfg["llm_backend"] == "openai" and cfg["openai_api_key"] == "k"
    assert cfg["normalize"] == {"dual": True}
    assert "anthropic_api_key" not in cfg          # a placeholder counts as not set here too
    assert config_warnings(path) == []


def test_an_older_config_with_those_settings_at_the_top_still_works(tmp_path):
    path = _write(tmp_path, {"bioportal_api_key": "k", "legacy": {"bioportal_api_key": "other"}})
    assert load_config(path)["bioportal_api_key"] == "k"
    text = "\n".join(config_warnings(path))
    assert "bioportal_api_key" in text and "legacy" in text


def test_the_example_config_has_no_unread_key_and_no_legacy_setting():
    path = ROOT / "config.example.json"
    assert config_warnings(path) == []
    assert not set(LEGACY_SETTINGS) & set(json.loads(path.read_text(encoding="utf-8")))


def test_the_example_config_names_the_settings_that_decide_an_extraction():
    cfg = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
    assert cfg["extract"]["extractor_a_model"] == "anthropic/claude-haiku-4.5"
    assert cfg["extract"]["extractor_b_model"] == "google/gemini-3-flash-preview"
    assert cfg["extract"]["judge_model"] == "anthropic/claude-sonnet-4.6"
    assert cfg["extract"]["numeric_claims_only"] is True
    assert cfg["design_screen"]["focus"] == "rwd"
    assert cfg["synthesis"]["profile"] == "diabetes-drugs-cancer"


def test_every_top_level_setting_the_code_reads_is_known():
    """The list in config.py is kept by hand; a new cfg.get("x") must be added to it."""
    read = set()
    for path in (ROOT / "src").rglob("*.py"):
        read |= set(re.findall(r"""\bcfg(?: or \{\}\))?\.get\(\s*["'](\w+)["']""",
                               path.read_text(encoding="utf-8")))
    assert {"extract", "openrouter_api_key"} <= read             # the search itself works
    # "resilience" is read from the normalize block, which that module also calls cfg.
    assert read - {"resilience"} <= set(KNOWN_SETTINGS) | set(LEGACY_SETTINGS)


def test_a_command_prints_the_warning_beside_its_json_not_in_it(tmp_path, capsys):
    from living_evidence.tools.schema.cli import main
    store = tmp_path / "store"
    main(["init", str(store), "--query", "q"])
    path = _write(tmp_path, {"models": {"extract": "a/b"}})
    capsys.readouterr()
    main(["extract", "--store", str(store), "--config", str(path), "--dry-run"])
    out, err = capsys.readouterr()
    json.loads(out)
    assert "models.extract" in err


@pytest.mark.parametrize("command", ["normalize"])
def test_normalize_reads_its_backend_from_the_legacy_block(tmp_path, capsys, command):
    from living_evidence.tools.schema.cli import main
    path = _write(tmp_path, {"legacy": {"llm_backend": "openai"}})
    main([command, "--store", str(tmp_path / "store"), "--config", str(path)])
    assert "openai_api_key not set" in capsys.readouterr().out
