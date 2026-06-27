"""Plan A exit criterion: the state-ledger lifecycle end-to-end via the CLI.

init -> intent -> (intent edit bumps version) -> decide -> status reflects all of it.
No network: this test drives the state CLI commands only (not `find`).
"""
import json
import subprocess
import sys


def _run(*args):
    return subprocess.run(
        [sys.executable, "-m", "living_evidence.tools.schema.cli", *args],
        capture_output=True, text=True,
    )


def _protocol(tmp_path, scope):
    p = tmp_path / "p.json"
    p.write_text(json.dumps({
        "research_question": "GLP-1 RA and cancer?",
        "picos": {"intervention": "GLP-1 RA", "outcome": "any"},
        "inclusion": ["human GLP-1 RA + cancer"], "exclusion": ["non-GLP-1"],
        "scope_string": scope,
    }))
    return str(p)


def test_plan_a_ledger_lifecycle(tmp_path):
    store = tmp_path / "store"

    assert _run("init", str(store), "--query", "glp-1 cancer").returncode == 0
    assert _run("intent", "--store", str(store),
                "--from", _protocol(tmp_path, "scope v1")).returncode == 0
    assert _run("intent", "--store", str(store),
                "--from", _protocol(tmp_path, "scope v2")).returncode == 0
    assert _run("decide", "--store", str(store),
                "broadened to union boundary", "--actor", "user").returncode == 0

    res = _run("status", "--store", str(store), "--format", "json")
    assert res.returncode == 0
    st = json.loads(res.stdout)

    assert st["query"] == "glp-1 cancer"
    assert st["protocol"]["version"] == 2
    assert st["protocol"]["scope_string"] == "scope v2"
    assert len(st["protocol"]["history"]) == 1
    assert st["protocol"]["history"][0]["scope_string"] == "scope v1"
    assert len(st["decisions"]) == 1
    assert st["decisions"][0]["note"] == "broadened to union boundary"
    assert st["phases"]["extract"]["status"] == "blocked"
    assert st["phases"]["find"]["status"] == "pending"
    assert "find" in st["next_action"].lower()
    assert sum(1 for e in st["lineage"] if e["kind"] == "intent-bump") == 2
