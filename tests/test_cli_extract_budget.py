"""Command-line cost controls: the extraction dry run, the per-run cap and the
project budget."""
import io
import json

import pytest

from living_evidence.agent import openrouter_judge
from living_evidence.tools.schema.cli import main
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Study

TEXT = "Adults with T2D received GLP-1 RA versus DPP-4i. Thyroid cancer HR 1.20 (0.90-1.60)."
CALL_COST = 0.02


@pytest.fixture
def project(tmp_path, capsys):
    store = tmp_path / "store"
    assert main(["init", str(store), "--query", "glp-1 cancer"]) == 0
    (store / "studies").mkdir(exist_ok=True)
    (store / "fulltext").mkdir(exist_ok=True)
    write_node(Study(study_id="s_1", venue_type="peer-reviewed-journal",
                     identifiers={"pmid": "30000001"}, title="Study one"),
               store / "studies" / "s_1.json")
    (store / "fulltext" / "s_1.txt").write_text(TEXT, encoding="utf-8")
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"openrouter_api_key": "sk-test"}), encoding="utf-8")
    capsys.readouterr()
    return store, cfg


@pytest.fixture
def model_api(monkeypatch):
    """A stand-in for the model service: every request costs CALL_COST."""
    sent = []

    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def urlopen(request, timeout=None):
        sent.append(request.full_url)
        return _Resp(json.dumps({
            "model": "anthropic/claude-haiku-4.5",
            "usage": {"prompt_tokens": 10, "completion_tokens": 10, "cost": CALL_COST},
            "choices": [{"message": {"content": "[]"}}],
        }).encode())

    monkeypatch.setattr(openrouter_judge.urllib.request, "urlopen", urlopen)
    return sent


def _paid_run(monkeypatch, calls: int):
    """Replace the extraction run with one that makes `calls` model requests."""
    import living_evidence.tools.pipeline.extract_run as er
    seen = {}

    def run_extract(*_args, **kwargs):
        seen.update(kwargs)
        for _ in range(calls):
            openrouter_judge._default_post("https://example.invalid/v1", {},
                                           b'{"model": "anthropic/claude-haiku-4.5"}')
        return {"studies_extracted": 1, "claims": 0, "flagged_claims": 0, "needs_fulltext": []}

    monkeypatch.setattr(er, "run_extract", run_extract)
    return seen


def _state(store):
    return json.loads((store / "state.json").read_text(encoding="utf-8"))


def _files(root):
    return {(str(p.relative_to(root)), p.stat().st_size, p.stat().st_mtime_ns)
            for p in root.rglob("*") if p.is_file()}


def test_dry_run_needs_no_key_sends_nothing_and_writes_nothing(tmp_path, project, monkeypatch, capsys):
    store, _ = project
    no_key = tmp_path / "empty.json"
    no_key.write_text("{}", encoding="utf-8")

    def forbidden(*_args, **_kwargs):
        raise AssertionError("a dry run must not use the network")

    monkeypatch.setattr(openrouter_judge.urllib.request, "urlopen", forbidden)
    before = _files(store)

    rc = main(["extract", "--store", str(store), "--config", str(no_key), "--dry-run"])

    report = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert report["dry_run"] is True
    assert [s["study_id"] for s in report["would_extract"]] == ["s_1"]
    assert report["planned_calls"]["extractor_a"] == 1
    assert report["estimated_cost_usd"]["expected"] > 0
    assert "1 study would be extracted" in report["summary"]
    assert _files(store) == before


def test_run_stops_at_the_cap_and_records_what_was_spent(project, model_api, monkeypatch, capsys):
    store, cfg = project
    _paid_run(monkeypatch, calls=5)

    rc = main(["extract", "--store", str(store), "--config", str(cfg), "--quiet",
               "--max-cost", "0.03"])

    out = json.loads(capsys.readouterr().out)
    assert rc == 3
    assert "cost cap reached" in out["error"]
    assert out["spent_usd"] == pytest.approx(2 * CALL_COST)
    assert len(model_api) == 2                       # the third request was never sent
    assert _state(store)["spend_usd"]["extract"] == pytest.approx(2 * CALL_COST)


def test_spend_is_recorded_and_reported_for_a_run_that_finishes(project, model_api, monkeypatch, capsys):
    store, cfg = project
    _paid_run(monkeypatch, calls=2)

    rc = main(["extract", "--store", str(store), "--config", str(cfg), "--quiet"])

    assert rc == 0
    assert json.loads(capsys.readouterr().out)["spent_usd"] == pytest.approx(2 * CALL_COST)
    assert _state(store)["spend_usd"]["extract"] == pytest.approx(2 * CALL_COST)


def test_project_budget_caps_runs_and_then_refuses_new_ones(project, model_api, monkeypatch, capsys):
    store, cfg = project
    assert main(["budget", "--store", str(store), "--set", "0.03"]) == 0
    assert json.loads(capsys.readouterr().out)["budget_usd"] == 0.03
    _paid_run(monkeypatch, calls=5)

    assert main(["extract", "--store", str(store), "--config", str(cfg), "--quiet"]) == 3
    capsys.readouterr()
    assert main(["budget", "--store", str(store)]) == 0
    budget = json.loads(capsys.readouterr().out)
    assert budget["spent_usd"] == pytest.approx(2 * CALL_COST)
    assert budget["remaining_usd"] == 0

    sent_before = len(model_api)
    rc = main(["extract", "--store", str(store), "--config", str(cfg), "--quiet"])
    assert rc == 1
    assert "budget" in json.loads(capsys.readouterr().out)["error"]
    assert len(model_api) == sent_before             # refused before any request


def test_the_smaller_of_run_cap_and_remaining_budget_applies(project, model_api, monkeypatch, capsys):
    store, cfg = project
    assert main(["budget", "--store", str(store), "--set", "10"]) == 0
    _paid_run(monkeypatch, calls=5)
    rc = main(["extract", "--store", str(store), "--config", str(cfg), "--quiet",
               "--max-cost", "0.01"])
    assert rc == 3 and len(model_api) == 1


def test_reextract_outdated_is_off_unless_asked(project, model_api, monkeypatch, capsys):
    store, cfg = project
    seen = _paid_run(monkeypatch, calls=0)
    main(["extract", "--store", str(store), "--config", str(cfg), "--quiet"])
    assert seen["reextract_outdated"] is False
    main(["extract", "--store", str(store), "--config", str(cfg), "--quiet",
          "--reextract-outdated"])
    assert seen["reextract_outdated"] is True


def test_status_shows_recorded_spend_and_budget(project, model_api, monkeypatch, capsys):
    store, cfg = project
    main(["budget", "--store", str(store), "--set", "50"])
    _paid_run(monkeypatch, calls=2)
    main(["extract", "--store", str(store), "--config", str(cfg), "--quiet"])
    capsys.readouterr()

    main(["status", "--store", str(store), "--format", "text"])

    assert "spend: $0.04 of $50.00 budget" in capsys.readouterr().out
