"""The `label` command: dry run, a metered run, and its refusals."""
import io
import json

import pytest

from living_evidence.agent import openrouter_judge
from living_evidence.tools.schema.cli import main
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Claim, Facet, Finding, Study
from living_evidence.tools.synthesis.labels import labels_dir, read_label

ANSWER = {"analysis_type": "main", "adjustment": "fully_adjusted", "population_scope": "whole",
          "author_primary": None, "orientation": "as_listed", "reason": "stated comparison"}
CALL_COST = 0.001


@pytest.fixture
def project(tmp_path, capsys):
    store = tmp_path / "store"
    assert main(["init", str(store), "--query", "glp-1 cancer"]) == 0
    for name in ("studies", "claims"):
        (store / name).mkdir(exist_ok=True)
    write_node(Study(study_id="s_1", venue_type="peer-reviewed-journal", title="T",
                     claims=["c_1"]), store / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     population=Facet(label="Adults with type 2 diabetes"),
                     intervention=Facet(label="GLP-1 RA"),
                     comparator=Facet(label="DPP-4 inhibitors"),
                     outcome=Facet(label="thyroid cancer"),
                     finding=Finding(effect="HR", value=0.84, ci=[0.73, 0.97],
                                     quote="GLP-1 RA vs DPP-4i: HR 0.84 (0.73-0.97)")),
               store / "claims" / "c_1.json")
    capsys.readouterr()
    return store


@pytest.fixture
def model_api(monkeypatch):
    sent = []

    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def urlopen(request, timeout=None):
        sent.append(json.loads(request.data)["model"])
        return _Resp(json.dumps({
            "choices": [{"message": {"content": json.dumps(ANSWER)}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 900, "completion_tokens": 60, "cost": CALL_COST},
        }).encode())

    monkeypatch.setattr(openrouter_judge.urllib.request, "urlopen", urlopen)
    return sent


def _config(tmp_path, **values):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(values), encoding="utf-8")
    return str(path)


def test_dry_run_needs_no_key_calls_nothing_and_writes_nothing(tmp_path, project, monkeypatch, capsys):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("a dry run must not use the network")

    monkeypatch.setattr(openrouter_judge.urllib.request, "urlopen", forbidden)
    rc = main(["label", "--store", str(project), "--config", _config(tmp_path), "--dry-run"])
    plan = json.loads(capsys.readouterr().out)
    assert rc == 0 and plan["dry_run"] is True and plan["to_label"] == 1
    assert plan["planned_calls"]["reviewer"] == 2
    assert plan["models"]["model_a"] == "openai/gpt-6-luna"
    assert not labels_dir(project).exists()
    assert not (project / "_audit" / "model-cache").exists()


def test_a_run_writes_labels_and_records_what_it_spent(tmp_path, project, model_api, capsys):
    cfg = _config(tmp_path, openrouter_api_key="sk-test")
    rc = main(["label", "--store", str(project), "--config", cfg])
    result = json.loads(capsys.readouterr().out)
    assert rc == 0 and result["labelled"] == 1
    assert result["spent_usd"] == pytest.approx(2 * CALL_COST)
    label = read_label(project, "c_1")
    assert label.analysis_type == "main" and label.orientation == "as_listed"
    state = json.loads((project / "state.json").read_text(encoding="utf-8"))
    assert state["spend_usd"]["label"] == pytest.approx(2 * CALL_COST)
    # Two reviewers agreed, so no judge call was made.
    assert model_api == ["openai/gpt-6-luna", "anthropic/claude-haiku-5.5"]


def test_a_second_run_costs_nothing(tmp_path, project, model_api, capsys):
    cfg = _config(tmp_path, openrouter_api_key="sk-test")
    main(["label", "--store", str(project), "--config", cfg])
    capsys.readouterr()
    sent_before = len(model_api)
    main(["label", "--store", str(project), "--config", cfg])
    result = json.loads(capsys.readouterr().out)
    assert len(model_api) == sent_before and result["unchanged"] == 1


def test_models_come_from_config(tmp_path, project, model_api, capsys):
    cfg = _config(tmp_path, openrouter_api_key="sk-test",
                  synthesis={"label": {"model_a": "x/a", "model_b": "x/b"}})
    main(["label", "--store", str(project), "--config", cfg])
    assert model_api == ["x/a", "x/b"]


def test_a_run_without_a_key_is_refused(tmp_path, project, capsys):
    rc = main(["label", "--store", str(project), "--config", _config(tmp_path)])
    assert rc == 1 and "openrouter_api_key" in json.loads(capsys.readouterr().out)["error"]


def test_a_run_stops_at_its_cost_cap(tmp_path, project, model_api, capsys):
    cfg = _config(tmp_path, openrouter_api_key="sk-test")
    rc = main(["label", "--store", str(project), "--config", cfg, "--max-cost", "0.0005"])
    assert rc == 3 and len(model_api) == 1
    assert "cost cap reached" in json.loads(capsys.readouterr().out)["error"]
