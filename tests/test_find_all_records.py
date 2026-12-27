"""`find` and `refresh` screen every record PubMed has for the search, or say
how many a --retmax leaves out."""
import json

import pytest

from living_evidence.tools.schema.cli import main
from living_evidence.tools.sources import pubmed
from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import Picos, Protocol


@pytest.fixture
def project(tmp_path, monkeypatch, capsys):
    """A project whose search has 240 records in PubMed; nothing touches the network."""
    import living_evidence.tools.digest.gate as gate
    import living_evidence.tools.pipeline.find_digest as find_digest
    store, config = tmp_path / "store", tmp_path / "config.json"
    main(["init", str(store), "--query", "q"])
    state = load_state(store)
    state.protocol = Protocol(research_question="q", picos=Picos(), scope_string="scope")
    save_state(state, store)
    config.write_text(json.dumps({"citation_verify_cmd": ["true"]}))
    seen = {"count": 240, "searched": []}

    def search(query, retmax=50, *, audit=None, **kw):
        seen["searched"].append(retmax)
        audit["records_found"] = seen["count"]
        return []

    monkeypatch.setattr(pubmed, "count_pubmed", lambda query, **kw: seen["count"])
    monkeypatch.setattr(pubmed, "search_pubmed", search)
    monkeypatch.setattr(gate, "preflight_gate", lambda setup: None)
    monkeypatch.setattr(find_digest, "run_find_digest", lambda *a, **kw: {
        "accepted": 0, "queued": 0, "rejected": 0, "total": 0, "trials": 0})
    capsys.readouterr()

    def run(command, *extra):
        args = [command, *(["glp-1"] if command == "find" else []),
                "--store", str(store), "--config", str(config), *extra]
        code = main(args)
        out, err = capsys.readouterr()
        return code, json.loads(out), err

    return seen, run, store


def test_find_screens_every_record_by_default(project):
    seen, run, _ = project
    code, result, err = run("find")
    assert code == 0 and seen["searched"] == [240]
    assert result["records_found"] == 240 and result["unscreened"] == 0
    assert "not screened" not in err


def test_a_smaller_retmax_says_how_many_records_it_leaves_out(project):
    seen, run, _ = project
    code, result, err = run("find", "--retmax", "25")
    assert code == 0 and seen["searched"] == [25]
    assert result["unscreened"] == 215
    assert "215 of 240" in err and "not screened" in err


def test_a_search_pubmed_cannot_return_whole_is_refused_before_it_starts(project):
    seen, run, _ = project
    seen["count"] = 12_000
    code, result, _ = run("find")
    assert code == 1 and seen["searched"] == [] and "narrow the search" in result["error"]


def test_a_dry_run_refuses_what_the_run_would_refuse(project):
    seen, run, _ = project
    seen["count"] = 12_000
    code, result, _ = run("find", "--dry-run")
    assert code == 1 and "narrow the search" in result["error"]
    assert run("find", "--dry-run", "--retmax", "25")[0] == 0


def test_a_dry_run_counts_and_prices_the_search_without_running_it(project):
    seen, run, _ = project
    code, result, _ = run("find", "--dry-run")
    assert code == 0 and seen["searched"] == []
    assert result["dry_run"] is True and result["records"] == 240 and result["expected"] > 0
    _, limited, _ = run("find", "--dry-run", "--retmax", "25")
    assert limited["records"] == 25 and limited["unscreened"] == 215
    assert limited["expected"] < result["expected"]


def test_refresh_screens_every_new_record_by_default(project):
    seen, run, store = project
    run("refresh")
    assert seen["searched"] == [240]
    assert load_state(store).watermarks.get("pubmed")


def test_a_refresh_that_leaves_records_out_keeps_its_search_date(project):
    # Otherwise the next refresh starts after them and they are never screened.
    seen, run, store = project
    _, result, err = run("refresh", "--retmax", "25")
    assert result["stages"]["find"]["unscreened"] == 215 and "not screened" in err
    assert "pubmed" not in load_state(store).watermarks


def test_the_search_reports_how_many_records_pubmed_has():
    audit = {}
    pubmed.search_pubmed("q", retmax=1, audit=audit, fetch=lambda url: json.dumps(
        {"esearchresult": {"count": "240", "idlist": []}}).encode())
    assert audit["records_found"] == 240
