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


def test_ingest_cli_files_one_pdf_a_person_confirms(tmp_path, monkeypatch, capsys):
    import living_evidence.tools.ingest.run as ingest
    asked = []

    def file_pdf(store, name, study_id):
        asked.append((str(store), name, study_id))
        if name == "gone.pdf":
            raise ingest.NotFiled("gone.pdf is no longer waiting.")
        return {"pdf": name, "study_id": study_id, "method": "title", "score": 1.0}
    monkeypatch.setattr(ingest, "file_pdf", file_pdf)
    monkeypatch.setattr(ingest, "run_ingest", lambda *a, **k: 1 / 0)
    command = ["ingest", "--store", str(tmp_path)]
    assert main([*command, "--confirm", "a.pdf", "--study-id", "s_1"]) == 0
    assert json.loads(capsys.readouterr().out)["study_id"] == "s_1" and asked == [(str(tmp_path), "a.pdf", "s_1")]
    assert main([*command, "--confirm", "gone.pdf", "--study-id", "s_1"]) == 1
    assert "no longer waiting" in capsys.readouterr().out
    assert main([*command, "--confirm", "a.pdf"]) == 1 and main([*command, "--study-id", "s_1"]) == 1
