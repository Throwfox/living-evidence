"""`LE find --embase-query/--wos-query`: extra sources join the same find run."""
import json

import pytest

from living_evidence.tools.sources.records import SourceRecord

FAKE_RESULT = {"accepted": 0, "queued": 0, "rejected": 0, "flagged": 0, "total": 0, "trials": 0}


def _rec(source, pmid):
    return SourceRecord(source=source, venue_type="peer-reviewed-journal", pmid=pmid, title=f"T{pmid}")


@pytest.fixture
def find_env(tmp_path, monkeypatch):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"citation_verify_cmd": ["true"],
                               "literature_search_home": str(tmp_path / "lit")}))
    import living_evidence.tools.sources.pubmed as pm
    import living_evidence.tools.sources.clinicaltrials as ct
    import living_evidence.tools.pipeline.find_digest as fd
    monkeypatch.setattr(pm, "search_pubmed", lambda *a, **k: [_rec("pubmed", "111")])
    monkeypatch.setattr(ct, "search_clinicaltrials", lambda *a, **k: [])
    seen = {}

    def spy(records, trials, gate, store_dir, **kw):
        seen["records"] = records
        return dict(FAKE_RESULT)

    monkeypatch.setattr(fd, "run_find_digest", spy)
    return tmp_path, cfg, seen


def test_find_merges_extra_source_records_and_reports_per_source(find_env, monkeypatch, capsys):
    tmp_path, cfg, seen = find_env
    import living_evidence.tools.sources.literature_search_sources as lss
    asked = {}

    def fake_fetch(queries, *, home, retmax, **kw):
        asked.update(queries=dict(queries), home=home, retmax=retmax)
        return ([_rec("wos", "222")], {"embase": 0, "wos": 1},
                {"embase": "AUTH_FAIL (embase): HTTP 401: Invalid API Key"})

    monkeypatch.setattr(lss, "fetch_extra_records", fake_fetch)

    from living_evidence.tools.schema.cli import main
    rc = main(["find", "pubmed q", "--embase-query", "E q", "--wos-query", "W q", "--retmax", "7",
               "--store", str(tmp_path / "store"), "--config", str(cfg)])

    assert rc == 0                                   # one source failing never fails find
    assert asked == {"queries": {"embase": "E q", "wos": "W q"}, "home": tmp_path / "lit", "retmax": 7}
    assert [r.source for r in seen["records"]] == ["pubmed", "wos"]   # PubMed first: wins dedup ties
    out = json.loads(capsys.readouterr().out)
    assert out["sources"] == {"pubmed": 1, "embase": 0, "wos": 1}
    assert out["source_errors"] == {"embase": "AUTH_FAIL (embase): HTTP 401: Invalid API Key"}


def test_find_without_extra_queries_reports_pubmed_only(find_env, capsys):
    tmp_path, cfg, seen = find_env
    from living_evidence.tools.schema.cli import main
    rc = main(["find", "pubmed q", "--store", str(tmp_path / "store"), "--config", str(cfg)])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["sources"] == {"pubmed": 1}
    assert "source_errors" not in out
