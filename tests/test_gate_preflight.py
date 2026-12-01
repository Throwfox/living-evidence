"""The citation gate must start from a default config, and `find` must refuse to
run (before searching or paying for screening) when it cannot."""
import json
import os
import sys
from pathlib import Path

import pytest

from living_evidence.tools.digest.gate import (
    LAUNCHER_MODULE, GateUnreachable, SubprocessGate, preflight_gate, resolve_gate,
)


def _fake_tool(home: Path, *, healthy: bool = True) -> Path:
    """A stand-in for skills/citation-verify: its own interpreter plus a wrapper."""
    (home / ".venv" / "bin").mkdir(parents=True)
    (home / ".venv" / "bin" / "python").symlink_to(sys.executable)
    (home / "scripts").mkdir()
    body = "import sys\nsys.exit(0)\n" if healthy else "raise ImportError('no deps')\n"
    (home / "scripts" / "cite-verify").write_text(body, encoding="utf-8")
    return home


def test_default_command_runs_the_bundled_launcher_with_this_interpreter(tmp_path):
    setup = resolve_gate({}, tmp_path / "config.json", environ={})
    assert setup.cmd == [sys.executable, "-m", LAUNCHER_MODULE]
    assert setup.bundled is True
    assert Path(setup.env["CITE_VERIFY_HOME"]).parts[-2:] == ("skills", "citation-verify")


def test_bare_python_in_the_documented_command_is_replaced(tmp_path):
    # config.example.json shipped ["python3", "-m", <launcher>] for months; on
    # macOS a bare python3 is usually an interpreter without this package.
    cfg = {"citation_verify_cmd": ["python3", "-m", LAUNCHER_MODULE]}
    setup = resolve_gate(cfg, tmp_path / "config.json", environ={})
    assert setup.cmd == [sys.executable, "-m", LAUNCHER_MODULE]


def test_a_custom_gate_command_is_used_as_given(tmp_path):
    setup = resolve_gate({"citation_verify_cmd": ["true"]}, tmp_path / "config.json",
                         environ={})
    assert setup.cmd == ["true"]
    assert setup.bundled is False
    assert setup.env == {}


def test_relative_tool_home_is_anchored_at_the_config_file(tmp_path):
    cfg_path = tmp_path / "proj" / "config.json"
    setup = resolve_gate({"cite_verify_home": "./vendor/gate"}, cfg_path, environ={})
    assert setup.env["CITE_VERIFY_HOME"] == str(tmp_path / "proj" / "vendor" / "gate")


def test_tool_reads_keys_from_the_same_config_directory(tmp_path):
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text("{}", encoding="utf-8")
    setup = resolve_gate({}, cfg_path, environ={})
    assert setup.env["OBSIDIAN_VAULT"] == str(tmp_path)


def test_settings_already_in_the_environment_win(tmp_path):
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text("{}", encoding="utf-8")
    setup = resolve_gate({"cite_verify_home": "./x"}, cfg_path,
                         environ={"CITE_VERIFY_HOME": "/opt/gate", "OBSIDIAN_VAULT": "/srv/v"})
    assert "CITE_VERIFY_HOME" not in setup.env
    assert "OBSIDIAN_VAULT" not in setup.env


def test_gate_passes_its_extra_environment_to_the_command():
    echo = [sys.executable, "-c",
            "import json, os; print(json.dumps({'status': os.environ['LE_TEST_FLAG']}))"]
    assert SubprocessGate(echo, env={"LE_TEST_FLAG": "seen"}).verify("pmid:1") == {"status": "seen"}


def test_preflight_rejects_a_command_that_does_not_exist(tmp_path):
    setup = resolve_gate({"citation_verify_cmd": [str(tmp_path / "no-such-gate")]},
                         tmp_path / "config.json", environ={})
    with pytest.raises(GateUnreachable, match="not found"):
        preflight_gate(setup)


def test_preflight_rejects_a_bundled_gate_that_is_not_installed(tmp_path):
    setup = resolve_gate({"cite_verify_home": str(tmp_path / "empty")},
                         tmp_path / "config.json", environ={})
    with pytest.raises(GateUnreachable, match=r"scripts/install\.sh"):
        preflight_gate(setup)


def test_preflight_rejects_a_bundled_gate_whose_tool_cannot_import(tmp_path):
    home = _fake_tool(tmp_path / "gate", healthy=False)
    setup = resolve_gate({"cite_verify_home": str(home)}, tmp_path / "config.json", environ={})
    with pytest.raises(GateUnreachable):
        preflight_gate(setup)


def test_preflight_accepts_a_working_bundled_gate(tmp_path):
    home = _fake_tool(tmp_path / "gate")
    setup = resolve_gate({"cite_verify_home": str(home)}, tmp_path / "config.json", environ={})
    preflight_gate(setup)  # no exception


def test_find_stops_before_search_and_screening_when_the_gate_cannot_start(
        tmp_path, monkeypatch, capsys):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "openrouter_api_key": "sk-test",
        "cite_verify_home": str(tmp_path / "not-installed"),
    }), encoding="utf-8")
    monkeypatch.delenv("CITE_VERIFY_HOME", raising=False)

    import living_evidence.agent.dual_reviewer_judge as judge_module
    import living_evidence.tools.sources.clinicaltrials as ct
    import living_evidence.tools.sources.pubmed as pm

    def forbidden(*_args, **_kwargs):
        raise AssertionError("nothing may run when the gate cannot start")

    monkeypatch.setattr(pm, "search_pubmed", forbidden)
    monkeypatch.setattr(ct, "search_clinicaltrials", forbidden)
    monkeypatch.setattr(judge_module, "DualReviewerRelevanceJudge", forbidden)

    from living_evidence.tools.schema.cli import main
    store = tmp_path / "store"
    rc = main(["find", "glp-1 cancer", "--store", str(store), "--config", str(cfg)])

    assert rc != 0
    out = json.loads(capsys.readouterr().out)
    assert "citation gate cannot start" in out["error"]
    assert "scripts/install.sh" in out["error"]
    assert not (store / "studies").exists()


def test_refresh_stops_before_anything_when_the_gate_cannot_start(
        tmp_path, monkeypatch, capsys):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "openrouter_api_key": "sk-test",
        "cite_verify_home": str(tmp_path / "not-installed"),
    }), encoding="utf-8")
    monkeypatch.delenv("CITE_VERIFY_HOME", raising=False)

    import living_evidence.tools.sources.pubmed as pm

    def forbidden(*_args, **_kwargs):
        raise AssertionError("nothing may run when the gate cannot start")

    monkeypatch.setattr(pm, "search_pubmed", forbidden)

    from living_evidence.tools.schema.cli import main
    store = tmp_path / "store"
    assert main(["init", str(store), "--query", "glp-1 cancer"]) == 0
    capsys.readouterr()
    rc = main(["refresh", "--store", str(store), "--config", str(cfg), "--quiet"])

    assert rc != 0
    out = json.loads(capsys.readouterr().out)
    assert "citation gate cannot start" in out["error"]
