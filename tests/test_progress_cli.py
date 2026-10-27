import json
from pathlib import Path
from living_evidence.tools.schema.cli import main


def test_extract_subparser_accepts_quiet():
    # argparse must not reject --quiet on extract (it errors before any network if missing)
    import argparse
    from living_evidence.tools.schema import cli
    # building the parser is internal; assert via main() arg parse: a bad store still
    # gets past arg parsing (fails later on missing config/keys), proving --quiet parsed.
    rc = main(["extract", "--store", "/nonexistent-store-xyz", "--config",
               "/nonexistent-config-xyz", "--quiet"])
    assert rc == 1   # reached the handler (no openrouter_api_key), not an argparse exit


def test_normalize_cli_forwards_explicit_vocab_root(tmp_path, monkeypatch, capsys):
    store = tmp_path / "store"
    store.mkdir()
    vocab = tmp_path / "vocab"
    vocab.mkdir()
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"openrouter_api_key": "test"}), encoding="utf-8")
    observed = {}

    monkeypatch.setattr(
        "living_evidence.tools.schema.cli._build_normalizer",
        lambda cfg, api_key: object())

    def fake_run(store_dir, normalizer, **kwargs):
        observed.update(kwargs)
        return {"run_id": "normalize-test", "completion_gate_passed": True,
                "completion_gate_reasons": []}

    monkeypatch.setattr(
        "living_evidence.tools.pipeline.normalize_run.run_normalize", fake_run)

    rc = main(["normalize", "--store", str(store), "--config", str(config),
               "--vocab-root", str(vocab), "--quiet"])

    assert rc == 0
    assert observed["vocab_root"] == vocab
    assert json.loads(capsys.readouterr().out)["run_id"] == "normalize-test"


def test_status_shows_running_line(tmp_path, capsys):
    # seed a state + an in-progress heartbeat
    from living_evidence.tools.state.io import save_state
    from living_evidence.tools.state.ledger import new_state
    save_state(new_state(str(tmp_path), now="2026-06-20T00:00:00+00:00", query="q"), tmp_path)
    (tmp_path / ".progress.json").write_text(json.dumps({
        "phase": "extract", "i": 7, "n": 11, "pct": 64, "done": False,
        "updated": "2026-06-20T12:00:00+00:00"}))
    main(["status", "--store", str(tmp_path), "--format", "text"])
    out = capsys.readouterr().out
    assert "running: extract 7/11 (64%)" in out


def test_status_no_running_line_when_absent(tmp_path, capsys):
    from living_evidence.tools.state.io import save_state
    from living_evidence.tools.state.ledger import new_state
    save_state(new_state(str(tmp_path), now="2026-06-20T00:00:00+00:00", query="q"), tmp_path)
    main(["status", "--store", str(tmp_path), "--format", "text"])
    assert "running:" not in capsys.readouterr().out
