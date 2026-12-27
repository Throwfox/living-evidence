"""Cancelling a run before its next model call, and metering calls made in worker threads."""
import pytest

from living_evidence.agent.concept_coder import LabelCode
from living_evidence.agent.estimate_labeler import ModelLabel
from living_evidence.tools.cost.meter import (
    BudgetExceeded, CostMeter, RunCancelled, active_meter, metering_in_context,
)
from living_evidence.tools.synthesis.code_run import run_codes
from living_evidence.tools.synthesis.label_run import run_labels
from living_evidence.tools.synthesis.profile import load_profile
from tests.test_synthesis_code_run import VOCAB, _claim, _store as _code_store
from tests.test_synthesis_label_run import _claim as _label_claim


def test_a_cancelled_meter_stops_before_the_next_call():
    meter = CostMeter()
    meter.check()                                   # nothing happens before a cancel
    assert meter.cancelled is False
    meter.cancel()
    assert meter.cancelled is True
    with pytest.raises(RunCancelled) as stop:
        meter.check()
    assert isinstance(stop.value, BudgetExceeded)   # stops a run the way a cost cap does
    assert stop.value.reason == "cancelled"


def test_code_run_workers_see_the_callers_meter(tmp_path):
    seen = []

    class _Coder:
        model_a = model_b = judge_model = "m"

        def code(self, facet, label):
            seen.append(active_meter())
            return LabelCode(status="unspecified")

    claims = [_claim(f"c_{i}", outcome=f"outcome {i}") for i in range(12)]
    store = _code_store(tmp_path, claims)
    meter = CostMeter()
    with metering_in_context(meter):
        run_codes(store, _Coder(), load_profile(), VOCAB, workers=4)
    assert seen and all(item is meter for item in seen)


def test_label_run_workers_see_the_callers_meter(tmp_path):
    from living_evidence.tools.schema.mdio import write_node
    from living_evidence.tools.schema.models import Study
    seen = []

    class _Labeler:
        def label(self, inputs):
            seen.append(active_meter())
            return ModelLabel(agreement="agreed", models=["a", "b"])

        def uncached_calls(self, inputs):
            return 2

    store = tmp_path / "store"
    (store / "studies").mkdir(parents=True)
    (store / "claims").mkdir()
    write_node(Study(study_id="s_1", venue_type="peer-reviewed-journal", title="T"),
               store / "studies" / "s_1.json")
    for i in range(8):
        write_node(_label_claim(f"c_{i}", value=0.5 + i / 100), store / "claims" / f"c_{i}.json")
    meter = CostMeter()
    with metering_in_context(meter):
        run_labels(store, _Labeler(), workers=4)
    assert len(seen) == 8 and all(item is meter for item in seen)
