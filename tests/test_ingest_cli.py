import json
from living_evidence.tools.schema.cli import main


def test_ingest_cli_prints_result_and_passes_dry_run(tmp_path, monkeypatch, capsys):
    captured = {}
    def fake_run(store, *, pdf_to_text=None, dry_run=False):
        captured["store"] = str(store)
        captured["dry_run"] = dry_run
        return {"matched": [{"pdf": "a.pdf", "study_id": "s_1", "method": "doi", "score": 1.0}],
                "unmatched": [], "ambiguous": [], "errors": []}
    monkeypatch.setattr("living_evidence.tools.ingest.run.run_ingest", fake_run)
    rc = main(["ingest", "--store", str(tmp_path), "--dry-run"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["matched"][0]["study_id"] == "s_1"
    assert captured["dry_run"] is True
