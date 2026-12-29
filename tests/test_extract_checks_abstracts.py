"""Extract checks each study against its abstract as soon as its findings are saved: is every
ratio the abstract prints among them? The check never holds an extraction back."""
import json

import pytest

from living_evidence.agent import openrouter_fidelity
from living_evidence.tools.cost.meter import CostMeter, RunCancelled
from living_evidence.tools.fidelity.results import completeness_results
from living_evidence.tools.fidelity.run import load_rows
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.steps import extract_step, fidelity_step
from living_evidence.tools.state.io import load_state
from living_evidence.tools.state.step_status import step_statuses
from tests.fake_models import FakeModels, project_files, scrubbed
from tests.test_parallel_steps import _cfg, _extract, _project, _quiet

FOUND = "Thyroid cancer was rarer (HR {:.2f}; 95% CI {:.2f}-{:.2f})."
MISSED = "Liver cancer was rarer (HR 0.31; 95% CI 0.20-0.45)."


def _store(root, studies=4):
    """Studies whose paper prints six results. The abstract repeats the first one, and in the
    even studies it also has one that the paper's text does not give."""
    store = _project(root, studies)
    for i in range(1, studies + 1):
        path, value = store / "studies" / f"s_{i:02}.json", 0.5 + (i * 7 % 90) / 100
        body = FOUND.format(value, value - .1, value + .1) + (" " + MISSED if i % 2 == 0 else "")
        write_node(read_node(path).model_copy(update={"body": body}), path)
    return store


def _asked_about_abstracts(models):
    return [q for q in models.asked if json.loads(q)["messages"][0]["content"] == openrouter_fidelity._SYSTEM]


@pytest.mark.parametrize("workers", [1, 4])
def test_each_study_is_checked_as_it_is_extracted(tmp_path, monkeypatch, workers):
    models, store = FakeModels(delay=0.002).install(monkeypatch), _store(tmp_path)
    check = _extract(store, workers)["abstract_check"]
    assert (check["numbers"], check["matched"], check["missing"], check["checked"]) == (6, 4, 2, 4)
    assert check["asked"] == 2 == len(_asked_about_abstracts(models))        # rules settle the others
    assert check["rechecked"] == ["s_01", "s_02", "s_03", "s_04"] and check["errors"] == []
    rows = {row["study_id"]: [n["status"] for n in row["numbers"]] for row in load_rows(store)}
    assert rows == {"s_01": ["matched"], "s_02": ["matched", "missing"], "s_03": ["matched"], "s_04": ["matched", "missing"]}
    found = completeness_results(store)
    assert found["counts"]["to_check"] == 0 and not any(s["changed"] for s in found["studies"])
    phase = load_state(store).phases["fidelity"]
    assert phase.counts["missing"] == 2 and phase.last_run
    assert "fidelity" not in step_statuses(store, load_state(store))


def test_one_worker_and_four_write_the_same_check(tmp_path, monkeypatch):
    FakeModels(delay=0.002).install(monkeypatch)
    made = []
    for workers in (1, 4):
        store = _store(tmp_path / str(workers))
        made.append((scrubbed(_extract(store, workers)["abstract_check"]), project_files(store, "fidelity")))
    assert made[0] == made[1]


def test_it_writes_what_the_button_writes(tmp_path, monkeypatch):
    FakeModels().install(monkeypatch)
    store = _store(tmp_path)
    _extract(store, 1)
    in_extract = project_files(store, "fidelity")
    for path in (store / "fidelity").glob("*.json"):
        path.unlink()
    fidelity_step(store, _cfg(), on_progress=_quiet)
    assert project_files(store, "fidelity") == in_extract


def test_a_rerun_checks_only_the_studies_it_extracts(tmp_path, monkeypatch):
    models, store = FakeModels().install(monkeypatch), _store(tmp_path)
    _extract(store, 1)
    before = {row["study_id"]: row for row in load_rows(store)}
    models.asked.clear()
    result = extract_step(store, _cfg(), study_ids=["s_02"], look_online=False, on_progress=_quiet)
    assert result["abstract_check"]["rechecked"] == ["s_02"] and result["abstract_check"]["this_run"]["numbers"] == 2
    after = {row["study_id"]: row for row in load_rows(store)}
    assert all(after[s] == before[s] for s in ("s_01", "s_03", "s_04"))
    models.asked.clear()
    assert "abstract_check" not in _extract(store, 1) and not models.asked             # nothing to extract


def test_a_check_that_fails_keeps_the_extraction_and_is_reported(tmp_path, monkeypatch):
    from living_evidence.tools.fidelity import run
    FakeModels().install(monkeypatch)
    real = run.check_study

    def check(store, study_id, *args, **more):
        if study_id == "s_02":
            raise OSError("disk full")
        return real(store, study_id, *args, **more)
    monkeypatch.setattr(run, "check_study", check)
    store = _store(tmp_path)
    result = _extract(store, 4)
    assert result["studies_extracted"] == 4 and result["claims"] == 24
    assert result["abstract_check"]["errors"] == [
        {"study_id": "s_02", "pmid": "30000002", "error": "OSError: disk full"}]
    assert completeness_results(store)["counts"]["to_check"] == 1                      # the button takes it up


def test_without_an_answer_from_the_model_the_number_waits(tmp_path, monkeypatch):
    class Silent(FakeModels):
        def answer(self, system, user):
            return "no" if system == openrouter_fidelity._SYSTEM else super().answer(system, user)
    Silent().install(monkeypatch)
    store = _store(tmp_path, studies=2)
    result = _extract(store, 1)
    assert result["studies_extracted"] == 2 and result["abstract_check"]["errors"] == []
    row = next(s for s in completeness_results(store)["studies"] if s["study_id"] == "s_02")
    assert row["reason"] == "no_answer"
    from living_evidence.tools.step_summary import step_summary
    assert "A model still has to look at some numbers in the abstract of 1 study." in step_summary(store, "extract")["lines"]


def test_a_stop_during_the_check_keeps_the_findings(tmp_path, monkeypatch):
    meter = CostMeter()

    class Stops(FakeModels):
        def answer(self, system, user):
            if system == openrouter_fidelity._SYSTEM:
                meter.cancel()
            return super().answer(system, user)
    Stops().install(monkeypatch)
    store = _store(tmp_path)
    with pytest.raises(RunCancelled):
        _extract(store, 1, meter)
    assert [len(read_node(store / "studies" / f"s_0{i}.json").claims) for i in (1, 2, 3, 4)] == [6, 6, 0, 0]
    FakeModels().install(monkeypatch)
    result = _extract(store, 1)
    assert result["skipped"] == 2 and result["abstract_check"]["rechecked"] == ["s_03", "s_04"]


def test_a_finding_set_aside_as_a_repeat_still_counts(tmp_path):
    """Extract sets repeats aside once all studies are read, so after the checks: the saved
    rows then follow, without asking a model again."""
    from living_evidence.tools.claims.repeats_store import set_repeats_aside
    from living_evidence.tools.fidelity.run import check_study, refresh_studies
    from tests.test_completeness_check import Judge, add_claim, add_study
    add_study(tmp_path)
    add_claim(tmp_path, "c_again")
    node = tmp_path / "studies" / "s_1.json"
    study = read_node(node)
    write_node(study.model_copy(update={"claims": sorted({*study.claims, "c_again"})}), node)
    judge = Judge()
    check_study(tmp_path, "s_1", judge)
    assert set_repeats_aside(tmp_path)["set_aside"] == 1
    refresh_studies(tmp_path, ["s_1"])
    [study] = completeness_results(tmp_path)["studies"]
    assert not study["changed"] and [n["status"] for n in load_rows(tmp_path)[0]["numbers"]].count("matched") == 1
    assert judge.asked == []


# ---- the estimate ----

def test_the_estimate_of_extract_includes_the_check(tmp_path, monkeypatch):
    models, store = FakeModels().install(monkeypatch), _store(tmp_path)
    path = store / "studies" / "s_01.json"                      # a number without its interval always needs the model
    write_node(read_node(path).model_copy(update={"body": "The HR for thyroid cancer was 0.57."}), path)
    plan = extract_step(store, _cfg(), dry_run=True, look_online=False)
    assert plan["planned_calls"]["abstract_check"] == 1 and plan["models"]["abstract_check"]
    assert "the estimate includes that" in plan["summary"] and "checks" not in plan
    assert not models.asked and not (store / "fidelity").exists()


def test_the_check_adds_to_the_cost(tmp_path):
    from living_evidence.tools.cost.estimate import _CHECK_INSTRUCTIONS, estimate_check
    from living_evidence.tools.cost.prices import price_table
    from living_evidence.tools.schema.steps import FIDELITY_DEFAULT_MODEL
    work = [{"chars": 2000, "numbers": 3, "without_interval": 0}, {"chars": 2000, "numbers": 2, "without_interval": 1},
            {"chars": 2000, "numbers": 0, "without_interval": 0}]
    found = estimate_check(work, FIDELITY_DEFAULT_MODEL, price_table({}))
    assert found["calls"] == 1 and 0.01 < found["expected"] < 0.06 and found["expected"] * 1.5 < found["high"]
    assert estimate_check(work, "acme/unknown", price_table({}))["unpriced_models"] == ["acme/unknown"]
    assert estimate_check(work[2:], "acme/unknown", price_table({})) == {
        "calls": 0, "expected": 0.0, "high": 0.0, "unpriced_models": []}
    assert abs(_CHECK_INSTRUCTIONS - len(openrouter_fidelity._SYSTEM)) < 250
