import json
import subprocess
import sys

from living_evidence.tools.digest import cite_gate_launcher


def _run(args, cwd, env=None):
    return subprocess.run(
        [sys.executable, "-m", "living_evidence.tools.digest.cite_gate_launcher", *args],
        capture_output=True, text=True, cwd=cwd, env=env,
    )


def test_no_identifier_fails_closed(tmp_path):
    res = _run([], cwd=tmp_path)
    assert res.returncode == 1
    out = json.loads(res.stdout)
    assert out["status"] == "unverified"


def test_unset_home_fails_closed_with_json(tmp_path, monkeypatch):
    # No CITE_VERIFY_HOME and the pinned config does not exist -> clean JSON,
    # non-zero, no traceback. LIVING_EVIDENCE_CONFIG pins the sole config source
    # so the repo-root fallback can't rescue it (deterministic fail-closed).
    env = {k: v for k, v in __import__("os").environ.items() if k != "CITE_VERIFY_HOME"}
    env["LIVING_EVIDENCE_CONFIG"] = str(tmp_path / "missing.json")
    res = _run(["pmid:12345678"], cwd=tmp_path, env=env)
    assert res.returncode == 1
    out = json.loads(res.stdout)
    assert out["status"] == "unverified"
    assert "Traceback" not in res.stdout


def test_missing_skill_under_home_fails_closed(tmp_path):
    env = dict(__import__("os").environ, CITE_VERIFY_HOME=str(tmp_path / "nope"))
    res = _run(["pmid:12345678"], cwd=tmp_path, env=env)
    assert res.returncode == 1
    out = json.loads(res.stdout)
    assert out["status"] == "unverified"
    assert "not found" in out["note"]


def test_corrupt_config_does_not_crash(tmp_path):
    # Corrupt pinned config -> JSONDecodeError is swallowed, fail closed cleanly.
    cfg = tmp_path / "config.json"
    cfg.write_text("not json{")
    env = {k: v for k, v in __import__("os").environ.items() if k != "CITE_VERIFY_HOME"}
    env["LIVING_EVIDENCE_CONFIG"] = str(cfg)
    res = _run(["pmid:12345678"], cwd=tmp_path, env=env)
    assert res.returncode == 1
    out = json.loads(res.stdout)
    assert out["status"] == "unverified"
    assert "Traceback" not in res.stdout


def test_repo_root_config_fallback(tmp_path, monkeypatch):
    # The whole point of the cwd-independence fix: invoked from an unrelated cwd
    # with no env and no cwd config, the launcher still resolves cite_verify_home
    # from the repo-root config.json. Use a synthetic repo/config so the test does
    # not depend on a developer's ignored, potentially secret config.json.
    repo = tmp_path / "repo"
    elsewhere = tmp_path / "elsewhere"
    repo.mkdir(); elsewhere.mkdir()
    (repo / "config.json").write_text(
        json.dumps({"cite_verify_home": "vendor/citation-vault"}), encoding="utf-8")
    monkeypatch.chdir(elsewhere)
    monkeypatch.delenv("CITE_VERIFY_HOME", raising=False)
    monkeypatch.delenv("LIVING_EVIDENCE_CONFIG", raising=False)
    monkeypatch.setattr(cite_gate_launcher, "_REPO_ROOT", repo)

    assert cite_gate_launcher._skill_home() == repo / "vendor" / "citation-vault"


def _fake_tool(home, body="import sys\nsys.exit(0)\n"):
    (home / ".venv" / "bin").mkdir(parents=True)
    (home / ".venv" / "bin" / "python").symlink_to(sys.executable)
    (home / "scripts").mkdir()
    (home / "scripts" / "cite-verify").write_text(body, encoding="utf-8")
    return home


def test_self_check_reports_ok_for_a_working_tool(tmp_path):
    home = _fake_tool(tmp_path / "gate")
    env = dict(__import__("os").environ, CITE_VERIFY_HOME=str(home))
    res = _run(["--self-check"], cwd=tmp_path, env=env)
    assert res.returncode == 0
    assert json.loads(res.stdout)["status"] == "ok"


def test_self_check_fails_when_the_tool_is_not_installed(tmp_path):
    env = dict(__import__("os").environ, CITE_VERIFY_HOME=str(tmp_path / "nope"))
    res = _run(["--self-check"], cwd=tmp_path, env=env)
    assert res.returncode == 1
    assert "not found" in json.loads(res.stdout)["note"]


def test_self_check_fails_when_the_tool_cannot_start(tmp_path):
    home = _fake_tool(tmp_path / "gate", body="raise ImportError('missing dependency')\n")
    env = dict(__import__("os").environ, CITE_VERIFY_HOME=str(home))
    res = _run(["--self-check"], cwd=tmp_path, env=env)
    assert res.returncode == 1
    out = json.loads(res.stdout)
    assert out["status"] == "unverified"
    assert "missing dependency" in out["note"]


def test_bundled_tool_is_the_default_home(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "skills" / "citation-verify").mkdir(parents=True)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    monkeypatch.delenv("CITE_VERIFY_HOME", raising=False)
    monkeypatch.delenv("LIVING_EVIDENCE_CONFIG", raising=False)
    monkeypatch.setattr(cite_gate_launcher, "_REPO_ROOT", repo)

    assert cite_gate_launcher._skill_home() == repo / "skills" / "citation-verify"


def test_a_pinned_config_disables_the_bundled_default(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "skills" / "citation-verify").mkdir(parents=True)
    monkeypatch.delenv("CITE_VERIFY_HOME", raising=False)
    monkeypatch.setenv("LIVING_EVIDENCE_CONFIG", str(tmp_path / "missing.json"))
    monkeypatch.setattr(cite_gate_launcher, "_REPO_ROOT", repo)

    assert cite_gate_launcher._skill_home() is None
