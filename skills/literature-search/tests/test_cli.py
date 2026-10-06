"""Thin argparse-level tests for scripts/cli.py (network faked via lit_search.http)."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

import lit_search.env as env_mod
import lit_search.http as http
from lit_search.http import HttpError

_CLI = Path(__file__).resolve().parents[1] / "scripts" / "cli.py"
FIXTURE = (Path(__file__).parent / "fixtures" / "embase_search_page.xml").read_text(encoding="utf-8")


def _load_cli():
    spec = importlib.util.spec_from_file_location("lit_cli", _CLI)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(autouse=True)
def _no_real_env_file(monkeypatch, tmp_path):
    # Never let a developer's real skills/literature-search/.env leak into tests.
    monkeypatch.setattr(env_mod, "SKILL_ENV_PATH", tmp_path / "absent.env")


def _run(monkeypatch, *argv):
    cli = _load_cli()
    monkeypatch.setattr(sys, "argv", ["cli.py", *argv])
    cli.main()


def test_search_embase_writes_records(tmp_path, monkeypatch):
    monkeypatch.setenv("ELSEVIER_API_KEY", "K")
    monkeypatch.delenv("ELSEVIER_INSTTOKEN", raising=False)
    seen = {}

    def fake_get_text(url, params, headers):
        seen.update(headers)
        return FIXTURE

    monkeypatch.setattr(http, "urllib_get_text", fake_get_text)
    out = tmp_path / "embase_q1.json"
    _run(monkeypatch, "search", "--source", "embase", "--query", "q", "--output", str(out), "--round", "2")
    recs = json.loads(out.read_text(encoding="utf-8"))
    assert [r["paper_id"] for r in recs] == ["EMBASE:2021042841", "EMBASE:2030000001"]
    assert {r["round"] for r in recs} == {2}
    assert seen["X-ELS-APIKey"] == "K"


def test_search_embase_reads_key_from_skill_env_file(tmp_path, monkeypatch):
    # setenv("") (not delenv) so monkeypatch restores whatever the loader writes.
    monkeypatch.setenv("ELSEVIER_API_KEY", "")
    monkeypatch.setenv("ELSEVIER_INSTTOKEN", "")
    env_file = tmp_path / ".env"
    env_file.write_text("ELSEVIER_API_KEY=from_dotenv\nELSEVIER_INSTTOKEN=\n", encoding="utf-8")
    monkeypatch.setattr(env_mod, "SKILL_ENV_PATH", env_file)
    seen = {}

    def fake_get_text(url, params, headers):
        seen.update(headers)
        return FIXTURE

    monkeypatch.setattr(http, "urllib_get_text", fake_get_text)
    _run(monkeypatch, "search", "--source", "embase", "--query", "q", "--output", str(tmp_path / "o.json"))
    assert seen == {"X-ELS-APIKey": "from_dotenv", "Accept": "application/daas-xml"}


def test_search_auth_failure_exits_2_with_fallback_hint(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ELSEVIER_API_KEY", "K")

    def denied(url, params, headers):
        raise HttpError(401)

    monkeypatch.setattr(http, "urllib_get_text", denied)
    out = tmp_path / "o.json"
    with pytest.raises(SystemExit) as exc:
        _run(monkeypatch, "search", "--source", "embase", "--query", "q", "--output", str(out))
    assert exc.value.code == 2
    err = capsys.readouterr().err  # readouterr() drains the buffer - read once
    assert "AUTH_FAIL" in err and "embase-parse" in err
    assert not out.exists()


def test_search_embase_without_key_exits_2(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("ELSEVIER_API_KEY", raising=False)
    with pytest.raises(SystemExit) as exc:
        _run(monkeypatch, "search", "--source", "embase", "--query", "q", "--output", str(tmp_path / "o.json"))
    assert exc.value.code == 2
    assert "ELSEVIER_API_KEY not set" in capsys.readouterr().err


def test_embase_parse(tmp_path, monkeypatch):
    ris = tmp_path / "e.ris"
    ris.write_text("TY  - JOUR\nTI  - T\nAN  - 7\nER  -\n", encoding="utf-8")
    out = tmp_path / "embase_manual.json"
    _run(monkeypatch, "embase-parse", "--input", str(ris), "--output", str(out))
    assert json.loads(out.read_text(encoding="utf-8"))[0]["paper_id"] == "EMBASE:7"


def test_search_wos_writes_records(tmp_path, monkeypatch):
    monkeypatch.setenv("WOS_STARTER_API_KEY", "W")
    seen = {}

    def fake_get_json(url, params, headers):
        seen.update(headers)
        return {"metadata": {"total": 1}, "hits": [{"uid": "WOS:9", "identifiers": {"pmid": "42"}}]}

    monkeypatch.setattr(http, "urllib_get_json", fake_get_json)
    out = tmp_path / "wos_q1.json"
    _run(monkeypatch, "search", "--source", "wos", "--query", "TS=(x)", "--output", str(out))
    [rec] = json.loads(out.read_text(encoding="utf-8"))
    assert rec["paper_id"] == "WOS:9" and rec["pmid"] == "42"
    assert seen["X-ApiKey"] == "W"


def test_search_wos_auth_failure_points_to_wos_parse(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("WOS_STARTER_API_KEY", "")
    with pytest.raises(SystemExit) as exc:
        _run(monkeypatch, "search", "--source", "wos", "--query", "q", "--output", str(tmp_path / "o.json"))
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "AUTH_FAIL (wos)" in err and "wos-parse" in err


def test_backfill_abstracts_rewrites_records_in_place(tmp_path, monkeypatch):
    recs = tmp_path / "all_records_dedup.json"
    recs.write_text(json.dumps([{"paper_id": "WOS:1", "pmid": "111", "abstract": None, "source": "wos"}]),
                    encoding="utf-8")
    cli = _load_cli()
    xml = ("<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>111</PMID><Article>"
           "<ArticleTitle>A</ArticleTitle><Abstract><AbstractText>Filled.</AbstractText></Abstract>"
           "</Article></MedlineCitation></PubmedArticle></PubmedArticleSet>")
    monkeypatch.setattr(cli, "_http_get_text", lambda url, params: xml)
    monkeypatch.setattr(cli, "_http_get_json", lambda url, params: pytest.fail("no esearch expected"))
    monkeypatch.setattr(sys, "argv", ["cli.py", "backfill-abstracts", "--records", str(recs)])
    cli.main()
    assert json.loads(recs.read_text(encoding="utf-8"))[0]["abstract"] == "Filled."


def test_sources_check_updates_state(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ELSEVIER_API_KEY", "K")
    monkeypatch.setenv("WOS_STARTER_API_KEY", "")
    cli = _load_cli()
    monkeypatch.setattr(cli._paperclip, "is_authenticated", lambda: False)
    state = tmp_path / "search_state.json"
    state.write_text(json.dumps({"slug": "s", "base_folder": "/b"}), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["cli.py", "sources-check", "--state", str(state)])
    cli.main()
    report = json.loads(capsys.readouterr().out)
    assert report["embase"]["api"] is True and report["wos"]["api"] is False
    saved = json.loads(state.read_text(encoding="utf-8"))
    assert saved["embase_config"]["api_key_present"] is True
    assert saved["wos_config"] == {"api_key_present": False}


def test_search_bad_query_exits_1_with_clean_message(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("WOS_STARTER_API_KEY", "W")

    def bad_query(url, params, headers):
        raise HttpError(400, '{"error":{"title":"Invalid syntax for the request"}}')

    monkeypatch.setattr(http, "urllib_get_json", bad_query)
    out = tmp_path / "o.json"
    with pytest.raises(SystemExit) as exc:
        _run(monkeypatch, "search", "--source", "wos", "--query", "TS=(x", "--output", str(out))
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert "QUERY_ERROR (wos): HTTP 400" in err and "Invalid syntax" in err
    assert "Traceback" not in err
    assert not out.exists()
