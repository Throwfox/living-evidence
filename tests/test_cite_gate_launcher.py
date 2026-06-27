import json
import subprocess
import sys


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


def test_repo_root_config_fallback(tmp_path):
    # The whole point of the cwd-independence fix: invoked from an unrelated cwd
    # with no env and no cwd config, the launcher still resolves cite_verify_home
    # from the repo-root config.json -> it does NOT fail with "not set".
    env = {k: v for k, v in __import__("os").environ.items() if k != "CITE_VERIFY_HOME"}
    env.pop("LIVING_EVIDENCE_CONFIG", None)
    res = _run(["pmid:12345678"], cwd=tmp_path, env=env)
    # Either it verifies (0) or the skill genuinely returns a verdict; in all
    # cases the home resolved, so the "not set" / "not found" notes must be absent.
    combined = res.stdout + res.stderr
    assert "cite_verify_home not set" not in combined
    assert "cite-verify not found" not in combined
