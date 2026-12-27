import json
import subprocess
import sys


def _run(*args):
    return subprocess.run(
        [sys.executable, "-m", "living_evidence.tools.schema.cli", *args],
        capture_output=True, text=True,
    )


def test_init_creates_state(tmp_path):
    store = tmp_path / "store"
    res = _run("init", str(store), "--query", "glp-1 cancer")
    assert res.returncode == 0
    out = json.loads(res.stdout)
    assert out["created"] is True
    state = json.loads((store / "state.json").read_text(encoding="utf-8"))
    assert state["query"] == "glp-1 cancer"
    assert state["phases"]["extract"]["status"] == "blocked"


def test_init_refuses_to_clobber(tmp_path):
    store = tmp_path / "store"
    _run("init", str(store))
    res = _run("init", str(store))
    assert res.returncode == 1
    out = json.loads(res.stdout)
    assert "error" in out
    assert "Traceback" not in res.stdout


def _protocol_file(tmp_path, scope):
    p = tmp_path / "protocol.json"
    p.write_text(json.dumps({
        "research_question": "Does GLP-1 RA affect cancer outcomes?",
        "picos": {"population": "cancer patients or general", "intervention": "GLP-1 RA",
                  "comparator": "any", "outcome": "any", "study_design": "any human"},
        "inclusion": ["human GLP-1 RA studies related to cancer"],
        "exclusion": ["non-GLP-1 interventions"],
        "scope_string": scope,
    }))
    return p


def test_intent_sets_protocol_and_echoes_scope(tmp_path):
    store = tmp_path / "store"
    _run("init", str(store))
    pf = _protocol_file(tmp_path, "GLP-1 and cancer (union)")
    res = _run("intent", "--store", str(store), "--from", str(pf))
    assert res.returncode == 0
    out = json.loads(res.stdout)
    assert out["version"] == 1
    assert out["scope_string"] == "GLP-1 and cancer (union)"
    state = json.loads((store / "state.json").read_text(encoding="utf-8"))
    assert state["protocol"]["scope_string"] == "GLP-1 and cancer (union)"


def test_intent_second_time_bumps_version(tmp_path):
    store = tmp_path / "store"
    _run("init", str(store))
    _run("intent", "--store", str(store), "--from", str(_protocol_file(tmp_path, "v1")))
    res = _run("intent", "--store", str(store), "--from", str(_protocol_file(tmp_path, "v2")))
    out = json.loads(res.stdout)
    assert out["version"] == 2
    state = json.loads((store / "state.json").read_text(encoding="utf-8"))
    assert state["protocol"]["scope_string"] == "v2"
    assert len(state["protocol"]["history"]) == 1


def test_intent_without_state_errors(tmp_path):
    res = _run("intent", "--store", str(tmp_path / "nostore"),
               "--from", str(_protocol_file(tmp_path, "x")))
    assert res.returncode == 1
    out = json.loads(res.stdout)
    assert "error" in out
    assert "Traceback" not in res.stdout


def test_status_json_reports_phase_and_next(tmp_path):
    store = tmp_path / "store"
    _run("init", str(store))
    res = _run("status", "--store", str(store), "--format", "json")
    assert res.returncode == 0
    out = json.loads(res.stdout)
    assert out["phases"]["extract"]["status"] == "blocked"
    assert "intent" in out["next_action"].lower()


def test_status_text_is_human_readable(tmp_path):
    store = tmp_path / "store"
    _run("init", str(store))
    _run("intent", "--store", str(store), "--from", str(_protocol_file(tmp_path, "scope")))
    res = _run("status", "--store", str(store), "--format", "text")
    assert res.returncode == 0
    assert "find" in res.stdout.lower()
    assert "next" in res.stdout.lower()


def test_status_without_state_errors(tmp_path):
    res = _run("status", "--store", str(tmp_path / "nope"))
    assert res.returncode == 1
    assert "Traceback" not in res.stdout


def test_status_corrupt_state_errors_cleanly(tmp_path):
    store = tmp_path / "store"
    store.mkdir()
    (store / "state.json").write_text("{ not valid json")
    res = _run("status", "--store", str(store))
    assert res.returncode == 1
    out = json.loads(res.stdout)
    assert "error" in out
    assert "Traceback" not in res.stdout


def test_decide_appends_decision(tmp_path):
    store = tmp_path / "store"
    _run("init", str(store))
    res = _run("decide", "--store", str(store), "relaxed population to union", "--actor", "user")
    assert res.returncode == 0
    out = json.loads(res.stdout)
    assert out["decisions"] == 1
    state = json.loads((store / "state.json").read_text(encoding="utf-8"))
    assert state["decisions"][0]["note"] == "relaxed population to union"
    assert state["decisions"][0]["actor"] == "user"


def test_decide_without_state_errors(tmp_path):
    res = _run("decide", "--store", str(tmp_path / "nope"), "x")
    assert res.returncode == 1
    assert "Traceback" not in res.stdout


def test_find_updates_ledger_and_uses_protocol_scope(tmp_path, monkeypatch):
    store = tmp_path / "store"
    _run("init", str(store))
    _run("intent", "--store", str(store), "--from", str(_protocol_file(tmp_path, "PROTO-SCOPE")))

    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"citation_verify_cmd": ["true"]}))

    import living_evidence.tools.sources.pubmed as pm
    import living_evidence.tools.sources.clinicaltrials as ct
    monkeypatch.setattr(pm, "search_pubmed", lambda *a, **k: [])
    monkeypatch.setattr(ct, "search_clinicaltrials", lambda *a, **k: [])

    captured = {}
    import living_evidence.tools.pipeline.find_digest as fd
    real = fd.run_find_digest
    def spy(records, trials, gate, store_dir, judge=None, query="", scope=None, **kw):
        captured["scope"] = scope
        return real(records, trials, gate, store_dir, judge=judge, query=query, scope=scope, **kw)
    monkeypatch.setattr(fd, "run_find_digest", spy)

    from living_evidence.tools.schema.cli import main
    rc = main(["find", "glp-1 cancer", "--retmax", "5", "--store", str(store), "--config", str(cfg)])
    assert rc == 0
    # find now passes the WHOLE protocol (not just the scope string) to the judge.
    from living_evidence.tools.find.relevance import ScreeningProtocol
    sp = captured["scope"]
    assert isinstance(sp, ScreeningProtocol)
    assert sp.scope_string == "PROTO-SCOPE"
    assert sp.label == "PROTO-SCOPE"
    assert sp.outcome == "any"
    assert sp.inclusion == ["human GLP-1 RA studies related to cancer"]
    assert sp.exclusion == ["non-GLP-1 interventions"]
    rendered = sp.render()
    assert "human GLP-1 RA studies related to cancer" in rendered
    assert "non-GLP-1 interventions" in rendered

    state = json.loads((store / "state.json").read_text(encoding="utf-8"))
    assert state["phases"]["find"]["status"] == "done"
    assert state["phases"]["find"]["last_run"] is not None


def test_extract_unblocks_and_records(tmp_path, monkeypatch):
    store = tmp_path / "store"
    _run("init", str(store))
    _run("intent", "--store", str(store), "--from", str(_protocol_file(tmp_path, "SCOPE")))
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"openrouter_api_key": "k", "ncbi_api_key": "n"}))

    import living_evidence.tools.pipeline.extract_run as er
    fake = {"studies_extracted": 1, "claims": 2, "flagged_claims": 1, "needs_fulltext": []}
    monkeypatch.setattr(er, "run_extract", lambda *a, **k: fake)

    from living_evidence.tools.schema.cli import main
    rc = main(["extract", "--store", str(store), "--config", str(cfg)])
    assert rc == 0
    state = json.loads((store / "state.json").read_text(encoding="utf-8"))
    assert state["phases"]["extract"]["status"] == "done"
    assert state["phases"]["extract"]["counts"]["claims"] == 2
