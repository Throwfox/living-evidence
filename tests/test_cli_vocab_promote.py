import json
from pathlib import Path
from living_evidence.tools.schema.cli import main
from living_evidence.tools.normalize.vocab import Vocab


def _vroot(tmp_path):
    v = tmp_path / "vocab"; v.mkdir()
    (v / "outcomes.json").write_text(json.dumps(
        [{"code": "p1", "label": "P", "status": "provisional", "crosswalk": {}}]), encoding="utf-8")
    return v


def test_dry_run_default_leaves_vocab_unchanged(tmp_path, monkeypatch, capsys):
    v = _vroot(tmp_path); before = (v / "outcomes.json").read_text(encoding="utf-8")
    monkeypatch.setattr("living_evidence.tools.normalize.promote.VOCAB_ROOT", v)
    ef = tmp_path / "edits.json"; ef.write_text(json.dumps({"outcomes": {"p1": {"promote": True}}}))
    rc = main(["vocab", "promote", str(ef)])
    assert rc == 0
    assert (v / "outcomes.json").read_text(encoding="utf-8") == before                 # dry-run: no write
    assert json.loads(capsys.readouterr().out)["promoted"] == 1


def test_apply_writes_and_records_phase(tmp_path, monkeypatch):
    v = _vroot(tmp_path)
    monkeypatch.setattr("living_evidence.tools.normalize.promote.VOCAB_ROOT", v)
    store = tmp_path / "store"; store.mkdir()
    main(["init", str(store), "--query", "q"])
    ef = tmp_path / "edits.json"; ef.write_text(json.dumps({"outcomes": {"p1": {"promote": True}}}))
    rc = main(["vocab", "promote", str(ef), "--apply", "--store", str(store)])
    assert rc == 0
    assert Vocab.load("outcomes", root=v).entries["p1"].status == "validated"
    state = json.loads((store / "state.json").read_text(encoding="utf-8"))
    assert state["phases"]["vocab_promote"]["status"] == "done"
