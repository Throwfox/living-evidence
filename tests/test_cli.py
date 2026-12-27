import json
import subprocess
import sys

from living_evidence.tools.schema.models import Study, StudySystem, VenueType
from living_evidence.tools.schema.mdio import write_md


def _run(*args):
    return subprocess.run(
        [sys.executable, "-m", "living_evidence.tools.schema.cli", *args],
        capture_output=True, text=True,
    )


def test_cli_validate_ok(tmp_path):
    studies = tmp_path / "studies"
    studies.mkdir()
    s = Study(study_id="s_ab12", study_class="observational",
              study_system=StudySystem.human, venue_type=VenueType.peer_reviewed_journal)
    path = studies / "s_ab12.json"
    write_md(s, path)
    res = _run("validate", str(path))
    assert res.returncode == 0
    out = json.loads(res.stdout)
    assert out["valid"] is True
    assert out["errors"] == []


def test_cli_validate_reports_errors_nonzero(tmp_path):
    claims = tmp_path / "claims"
    claims.mkdir()
    s = Study(study_id="x_bad", study_class="observational", study_system=StudySystem.human,
              venue_type=VenueType.preprint)
    path = claims / "x_bad.json"
    write_md(s, path)
    res = _run("validate", str(path))
    assert res.returncode == 1
    out = json.loads(res.stdout)
    assert out["valid"] is False
    assert len(out["errors"]) >= 1


def test_cli_read_emits_object_json(tmp_path):
    studies = tmp_path / "studies"
    studies.mkdir()
    s = Study(study_id="s_ab12", study_class="observational",
              study_system=StudySystem.human, venue_type=VenueType.peer_reviewed_journal)
    path = studies / "s_ab12.json"
    write_md(s, path)
    res = _run("read", str(path))
    assert res.returncode == 0
    out = json.loads(res.stdout)
    assert out["node_type"] == "study"
    assert out["study_id"] == "s_ab12"


def test_cli_validate_missing_path_emits_json_not_traceback(tmp_path):
    res = _run("validate", str(tmp_path / "studies" / "nope.json"))
    assert res.returncode == 1
    out = json.loads(res.stdout)  # stdout is clean JSON, not a traceback
    assert out["valid"] is False
    assert len(out["errors"]) >= 1
    assert "Traceback" not in res.stdout


def test_cli_read_missing_path_emits_json_error(tmp_path):
    res = _run("read", str(tmp_path / "nope.json"))
    assert res.returncode == 1
    out = json.loads(res.stdout)
    assert "error" in out
    assert "Traceback" not in res.stdout


def test_cli_find_invalid_config_emits_json_error(tmp_path):
    bad = tmp_path / "config.json"
    bad.write_text("not json{")
    res = _run("find", "glp-1 cancer", "--config", str(bad))
    assert res.returncode == 1
    out = json.loads(res.stdout)
    assert "error" in out
    assert "Traceback" not in res.stdout


def test_cli_find_accepts_scope_and_runs_without_openrouter_key(tmp_path, monkeypatch):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"citation_verify_cmd": ["true"]}))

    import living_evidence.tools.sources.pubmed as pm
    import living_evidence.tools.sources.clinicaltrials as ct
    monkeypatch.setattr(pm, "search_pubmed", lambda *a, **k: [])
    monkeypatch.setattr(ct, "search_clinicaltrials", lambda *a, **k: [])

    from living_evidence.tools.schema.cli import main
    rc = main(["find", "glp-1 cancer", "--scope", "GLP-1 AND cancer", "--retmax", "5",
               "--store", str(tmp_path / "store"), "--config", str(cfg)])
    assert rc == 0


def test_cli_find_fixed_pmids_uses_query_file_and_never_esearches(tmp_path, monkeypatch):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"citation_verify_cmd": ["true"]}))
    cohort = tmp_path / "pmids.json"
    cohort.write_text(json.dumps(["31985950", "40763222", "30354042"]))
    query_file = tmp_path / "query.txt"
    query_file.write_text("frozen exact query")
    raw_dir = tmp_path / "raw"

    import living_evidence.tools.sources.pubmed as pm
    import living_evidence.tools.sources.clinicaltrials as ct
    captured = {}

    def fixed(ids, **kwargs):
        captured["ids"] = ids
        captured["raw_dir"] = kwargs["raw_dir"]
        captured["batch_size"] = kwargs["batch_size"]
        kwargs["audit"].update({
            "mode": "fixed_pmids", "requested_ids": ids,
            "records": {}, "retrieved_ids": [], "missing_ids": ids,
        })
        return []

    def forbidden(*_args, **_kwargs):
        raise AssertionError("fixed cohort must not execute a live search")

    monkeypatch.setattr(pm, "fetch_pubmed_ids", fixed)
    monkeypatch.setattr(pm, "search_pubmed", forbidden)
    monkeypatch.setattr(ct, "search_clinicaltrials", forbidden)

    from living_evidence.tools.schema.cli import main
    rc = main([
        "find", "--query-file", str(query_file), "--pmid-file", str(cohort),
        "--raw-pubmed-dir", str(raw_dir), "--pubmed-batch-size", "2",
        "--store", str(tmp_path / "store"), "--config", str(cfg),
    ])
    assert rc == 0
    assert captured == {
        "ids": ["31985950", "40763222", "30354042"],
        "raw_dir": raw_dir,
        "batch_size": 2,
    }


def test_cli_find_builds_dual_judge_when_openrouter_key_present(tmp_path, monkeypatch):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "citation_verify_cmd": ["true"],
        "openrouter_api_key": "k",
        "relevance_judge": {
            "reviewer_a_model": "anthropic/claude-haiku-4.5",
            "reviewer_b_model": "google/gemini-3-flash-preview",
            "tiebreaker_model": "anthropic/claude-sonnet-4.6",
            "tiebreaker_enabled": True,
        },
    }))

    import living_evidence.tools.sources.pubmed as pm
    import living_evidence.tools.sources.clinicaltrials as ct
    monkeypatch.setattr(pm, "search_pubmed", lambda *a, **k: [])
    monkeypatch.setattr(ct, "search_clinicaltrials", lambda *a, **k: [])

    captured = {}
    import living_evidence.tools.pipeline.find_digest as fd
    real = fd.run_find_digest
    def spy(records, trials, gate, store_dir, judge=None, query="", scope=None, **kw):
        captured["judge_type"] = type(judge).__name__
        return real(records, trials, gate, store_dir, judge=judge, query=query, scope=scope, **kw)
    monkeypatch.setattr(fd, "run_find_digest", spy)

    from living_evidence.tools.schema.cli import main
    rc = main(["find", "glp-1 cancer", "--scope", "GLP-1 AND cancer", "--retmax", "5",
               "--store", str(tmp_path / "store"), "--config", str(cfg)])
    assert rc == 0
    assert captured["judge_type"] == "DualReviewerRelevanceJudge"
