"""The synthesis path on the command line: the project's profile, and refresh."""
import json
from pathlib import Path

import pytest

from living_evidence.tools.schema.cli import main
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Claim, Facet, Finding, Study
from living_evidence.tools.synthesis.codes import CodedFacet, StandardCodes, write_codes
from tests.test_synthesis_athena import athena  # noqa: F401  (fixture)

SHIPPED = (Path(__file__).resolve().parents[1] / "src" / "living_evidence" / "tools" /
           "synthesis" / "profiles" / "diabetes-drugs-cancer.json")


def _project(tmp_path, athena_dir, *, coded=True):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"standard_vocab": {"athena_dir": str(athena_dir),
                                                  "index_path": "idx.sqlite"}}), encoding="utf-8")
    store = tmp_path / "store"
    assert main(["init", str(store), "--query", "q"]) == 0
    for name in ("studies", "claims"):
        (store / name).mkdir(exist_ok=True)
    write_node(Study(study_id="s_1", venue_type="peer-reviewed-journal", title="T"),
               store / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO", population=Facet(label="p"),
                     intervention=Facet(label="i"), outcome=Facet(label="o"),
                     finding=Finding(effect="HR", value=1.0)), store / "claims" / "c_1.json")
    if coded:
        write_codes(store, StandardCodes(
            claim_id="c_1", study_id="s_1", population=CodedFacet(label="p"),
            intervention=CodedFacet(label="i"), outcome=CodedFacet(label="o")))
    assert main(["vocab-index", "build", "--config", str(cfg)]) == 0
    return cfg, store


def _own_profile(tmp_path, name):
    profile = json.loads(SHIPPED.read_text(encoding="utf-8"))
    profile["name"] = name
    path = tmp_path / f"{name}.json"
    path.write_text(json.dumps(profile), encoding="utf-8")
    return path


def test_a_profile_named_once_is_used_by_the_project_from_then_on(athena, tmp_path, capsys):
    cfg, store = _project(tmp_path, athena)
    own = _own_profile(tmp_path, "fractures-test")
    capsys.readouterr()

    assert main(["synthesize", "--store", str(store), "--config", str(cfg),
                 "--profile", str(own)]) == 0
    assert json.loads(capsys.readouterr().out)["profile"] == "fractures-test"
    state = json.loads((store / "state.json").read_text(encoding="utf-8"))
    assert state["synthesis_profile"] == str(own.resolve())

    assert main(["synthesize", "--store", str(store), "--config", str(cfg)]) == 0
    assert json.loads(capsys.readouterr().out)["profile"] == "fractures-test"


def test_a_dry_run_does_not_change_the_projects_profile(athena, tmp_path, capsys):
    cfg, store = _project(tmp_path, athena)
    own = _own_profile(tmp_path, "fractures-test")
    capsys.readouterr()
    assert main(["code", "--store", str(store), "--config", str(cfg), "--profile", str(own),
                 "--dry-run"]) == 0
    state = json.loads((store / "state.json").read_text(encoding="utf-8"))
    assert state.get("synthesis_profile") is None


def _captured_refresh(tmp_path, monkeypatch, cfg, store):
    from living_evidence.tools.digest import gate
    from living_evidence.tools.pipeline import refresh

    captured = {}

    def fake_refresh(store_dir, *, now, find_fn, tail_stages, **_kw):
        captured["tail"] = tail_stages
        return {"stages": {}, "watermark": {}, "mindate": None}

    monkeypatch.setattr(gate, "preflight_gate", lambda _setup: None)
    monkeypatch.setattr(refresh, "run_refresh", fake_refresh)
    assert main(["refresh", "--store", str(store), "--config", str(cfg), "--quiet"]) == 0
    return captured["tail"]


def test_refresh_runs_the_synthesis_path_not_the_old_tail(athena, tmp_path, monkeypatch, capsys):
    cfg, store = _project(tmp_path, athena)
    tail = _captured_refresh(tmp_path, monkeypatch, cfg, store)
    assert [(name, hard) for name, _fn, hard in tail] == [
        ("rescreen", False), ("extract", True), ("fidelity", False), ("code", True),
        ("label", True), ("synthesize", False), ("dashboard", False)]


def test_refresh_synthesis_stages_do_the_real_steps(athena, tmp_path, monkeypatch, capsys):
    cfg, store = _project(tmp_path, athena)
    stages = {name: fn for name, fn, _hard in _captured_refresh(tmp_path, monkeypatch, cfg, store)}
    # Without a model key the paid steps are skipped, as extraction is.
    assert stages["code"]() == {"skipped_all": "no openrouter_api_key"}
    assert stages["label"]() == {"skipped_all": "no openrouter_api_key"}
    result = stages["synthesize"]()
    assert result["counts"]["findings"] == 1
    assert (store / "synthesis" / "synthesis.json").exists()


def test_synthesize_refuses_when_nothing_is_coded(athena, tmp_path, capsys):
    cfg, store = _project(tmp_path, athena, coded=False)
    capsys.readouterr()
    assert main(["synthesize", "--store", str(store), "--config", str(cfg)]) == 1
    error = json.loads(capsys.readouterr().out)["error"]
    assert "run `standardize-terms` first" in error
    state = json.loads((store / "state.json").read_text(encoding="utf-8"))
    assert state["phases"]["aggregate"]["status"] != "done"


@pytest.mark.parametrize("command", ["code", "label"])
def test_a_cost_stop_in_code_or_label_says_saved_answers_are_reused(command):
    from living_evidence.tools.schema.cli import _cost_stop_note
    note = _cost_stop_note(command)
    assert "saved" in note and "not paid for again" in note
    assert "pays again" not in note
