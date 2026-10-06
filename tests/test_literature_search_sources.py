"""Embase / Web of Science records for `find`, via literature-search's CLI.

The runner is injected (no subprocess, no network): the fake below plays
literature-search's `cli.py search` / `backfill-abstracts` by writing the
--output / --records JSON file the real CLI would.
"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

from living_evidence.tools.sources import literature_search_sources as lss
from living_evidence.tools.sources.records import SourceRecord

HOME = Path("/skills/literature-search")

EMBASE_REC = {"paper_id": "EMBASE:2021042841", "title": "Semaglutide and cancer", "abstract": "Abs.",
              "authors": ["Doe J."], "year": 2023, "journal": "Nat Commun", "doi": "10.1038/x",
              "pmid": "36639383", "pub_type": "ar", "source": "embase", "round": 1}
WOS_REC = {"paper_id": "WOS:001106078700001", "title": "GLP-1RAs and HCC", "abstract": None,
           "authors": ["Roe, K"], "year": 2024, "journal": "J Hepatol", "doi": "10.1016/y",
           "pmid": "38000001", "pub_type": "Article, Early Access", "source": "wos", "round": 1}


def _arg(args, flag):
    return args[args.index(flag) + 1]


def fake_runner(by_source, *, fail=None, calls=None):
    """by_source: source -> records the CLI 'finds'. fail: source -> (code, stderr)."""
    def run(args, **kwargs):
        if calls is not None:
            calls.append(list(args))
        sub = args[2]
        if sub == "search":
            source = _arg(args, "--source")
            if fail and source in fail:
                code, err = fail[source]
                return SimpleNamespace(returncode=code, stdout="", stderr=err)
            Path(_arg(args, "--output")).write_text(json.dumps(by_source[source]), encoding="utf-8")
        elif sub == "backfill-abstracts":
            path = Path(_arg(args, "--records"))
            recs = json.loads(path.read_text(encoding="utf-8"))
            for r in recs:
                r["abstract"] = r["abstract"] or f"backfilled {r['pmid']}"
            path.write_text(json.dumps(recs), encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")
    return run


def test_to_source_record_maps_embase_fields():
    rec = lss.to_source_record(EMBASE_REC)
    assert rec == SourceRecord(source="embase", venue_type="peer-reviewed-journal", pmid="36639383",
                               doi="10.1038/x", title="Semaglutide and cancer", year=2023,
                               abstract="Abs.", raw_id="EMBASE:2021042841", pub_types=["Journal Article"])


def test_to_source_record_maps_document_types_onto_pubmed_vocabulary():
    # So find's deterministic design screen rejects editorials/letters/reviews from every source.
    assert lss.to_source_record({**EMBASE_REC, "pub_type": "ed"}).pub_types == ["Editorial"]
    assert lss.to_source_record({**EMBASE_REC, "pub_type": "re"}).pub_types == ["Review"]
    wos = lss.to_source_record({**WOS_REC, "pub_type": "Editorial Material"})
    assert wos.pub_types == ["Editorial"]
    assert lss.to_source_record(WOS_REC).pub_types == ["Journal Article"]   # "Early Access" ignored
    conf = lss.to_source_record({**EMBASE_REC, "pub_type": "cp"})
    assert conf.venue_type == "conference-abstract" and conf.pub_types == ["Congress"]


def test_search_extra_source_runs_cli_and_backfills_wos_abstracts():
    calls = []
    records, error = lss.search_extra_source("wos", 'TS=("x")', home=HOME, retmax=25,
                                             runner=fake_runner({"wos": [WOS_REC]}, calls=calls))
    assert error is None
    assert [r.raw_id for r in records] == ["WOS:001106078700001"]
    assert records[0].abstract == "backfilled 38000001"
    search, backfill = calls
    assert search[0] == sys.executable          # literature-search is pure stdlib: caller's interpreter
    assert search[1:3] == [str(HOME / "scripts" / "cli.py"), "search"]
    assert _arg(search, "--source") == "wos" and _arg(search, "--query") == 'TS=("x")'
    assert _arg(search, "--max-results") == "25"
    assert backfill[2] == "backfill-abstracts"


def test_search_extra_source_does_not_backfill_embase():
    calls = []
    lss.search_extra_source("embase", "q", home=HOME, retmax=5,
                            runner=fake_runner({"embase": [EMBASE_REC]}, calls=calls))
    assert [c[2] for c in calls] == ["search"]


def test_search_extra_source_reports_cli_failure_instead_of_raising():
    err = "Retrieved nothing\nAUTH_FAIL (embase): HTTP 401: Invalid API Key. Fallback: export RIS\n"
    records, error = lss.search_extra_source(
        "embase", "q", home=HOME, retmax=5, runner=fake_runner({}, fail={"embase": (2, err)}))
    assert records == []
    assert error == "AUTH_FAIL (embase): HTTP 401: Invalid API Key. Fallback: export RIS"


def test_fetch_extra_records_skips_blank_queries_and_collects_per_source_results():
    runner = fake_runner({"wos": [WOS_REC]}, fail={"embase": (1, "QUERY_ERROR (embase): HTTP 400: bad")})
    records, counts, errors = lss.fetch_extra_records(
        {"embase": "bad query", "wos": 'TS=("x")', "scopus": "ignored-unknown"}, home=HOME, retmax=10,
        runner=runner)
    assert [r.source for r in records] == ["wos"]
    assert counts == {"embase": 0, "wos": 1}
    assert errors == {"embase": "QUERY_ERROR (embase): HTTP 400: bad"}

    records, counts, errors = lss.fetch_extra_records({"embase": "  ", "wos": ""}, home=HOME, retmax=10,
                                                      runner=fake_runner({}))
    assert (records, counts, errors) == ([], {}, {})


def test_fetch_extra_records_without_home_reports_error_per_requested_source():
    records, counts, errors = lss.fetch_extra_records({"wos": "q"}, home=None, retmax=10,
                                                      runner=fake_runner({}))
    assert records == [] and counts == {"wos": 0}
    assert "literature_search_home" in errors["wos"]
