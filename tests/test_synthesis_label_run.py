"""The label pass: which claims are labelled, what is reused, what needs no model."""
import json

import pytest

from living_evidence.agent.estimate_labeler import (
    EstimateLabeler, LabelerUnreachable, ModelLabel,
)
from living_evidence.agent.json_chat import JsonChat
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import (
    Claim, EvidenceSpan, Facet, Finding, Study,
)
from living_evidence.tools.synthesis.label_run import (
    abstract_reports, evidence_position, plan_labels, run_labels,
)
from living_evidence.tools.synthesis.labels import labels_dir, read_label

ABSTRACT = ("GLP-1 RA use was associated with a lower risk of thyroid cancer "
            "(HR 0.84; 95% CI, 0.73-0.97) compared with DPP-4 inhibitors.")


def _claim(claim_id, *, value=0.84, ci=(0.73, 0.97), start=5000, study_id="s_1", effect="HR"):
    finding = Finding(effect=effect, value=value, ci=list(ci) if ci else None,
                      quote="HR 0.84 (0.73-0.97)") if value is not None else Finding(
                          direction="lower risk")
    return Claim(
        claim_id=claim_id, study_id=study_id, frame="PICO",
        population=Facet(label="Adults with type 2 diabetes"),
        intervention=Facet(label="GLP-1 RA"), comparator=Facet(label="DPP-4 inhibitors"),
        outcome=Facet(label=f"thyroid cancer {claim_id}"), finding=finding,
        evidence=[EvidenceSpan(field="population", quote="adults", chunk_id="ch_1",
                               document_sha256="d", start_char=10),
                  EvidenceSpan(field="finding", quote="HR 0.84", chunk_id="ch_2",
                               document_sha256="d", start_char=start)])


def _store(tmp_path, claims):
    store = tmp_path / "store"
    (store / "studies").mkdir(parents=True)
    (store / "claims").mkdir()
    study = Study(study_id="s_1", venue_type="peer-reviewed-journal", title="T",
                  claims=[c.claim_id for c in claims])
    write_node(study, store / "studies" / "s_1.json", body=ABSTRACT)
    for claim in claims:
        write_node(claim, store / "claims" / f"{claim.claim_id}.json")
    return store


class _Labeler:
    """Stand-in for the model labeller: counts calls, can fail for chosen outcomes."""

    def __init__(self, fail_for=()):
        self.calls = []
        self.fail_for = set(fail_for)

    def label(self, inputs):
        self.calls.append(inputs["outcome"])
        if inputs["outcome"] in self.fail_for:
            raise LabelerUnreachable("both models down")
        return ModelLabel(analysis_type="main", adjustment="fully_adjusted",
                          population_scope="whole", author_primary=True,
                          orientation="as_listed", agreement="agreed", models=["a", "b"])

    def uncached_calls(self, inputs):
        return 2


def test_numeric_findings_are_labelled_and_findings_in_words_are_not(tmp_path):
    store = _store(tmp_path, [_claim("c_1"), _claim("c_words", value=None)])
    result = run_labels(store, _Labeler())
    assert result["numeric_claims"] == 1 and result["labelled"] == 1
    assert read_label(store, "c_1").analysis_type == "main"
    assert read_label(store, "c_words") is None


def test_a_rerun_labels_nothing_again(tmp_path):
    store = _store(tmp_path, [_claim("c_1"), _claim("c_2")])
    run_labels(store, _Labeler())
    again = _Labeler()
    result = run_labels(store, again)
    assert again.calls == [] and result["labelled"] == 0 and result["unchanged"] == 2


def test_a_finding_that_changed_is_labelled_again(tmp_path):
    store = _store(tmp_path, [_claim("c_1"), _claim("c_2")])
    run_labels(store, _Labeler())
    write_node(_claim("c_2", value=0.91), store / "claims" / "c_2.json")
    again = _Labeler()
    run_labels(store, again)
    assert again.calls == ["thyroid cancer c_2"]


def test_abstract_and_position_are_filled_without_a_model(tmp_path):
    store = _store(tmp_path, [_claim("c_in", start=420),
                              _claim("c_out", value=1.37, ci=(1.02, 1.84), start=9000)])
    run_labels(store, _Labeler())
    inside, outside = read_label(store, "c_in"), read_label(store, "c_out")
    assert inside.in_abstract is True and inside.position == 420
    assert outside.in_abstract is False and outside.position == 9000


def test_one_failing_finding_does_not_stop_the_run(tmp_path):
    store = _store(tmp_path, [_claim("c_1"), _claim("c_2")])
    result = run_labels(store, _Labeler(fail_for={"thyroid cancer c_1"}))
    assert result["failed"] == ["c_1"] and result["labelled"] == 1
    assert read_label(store, "c_1") is None and read_label(store, "c_2") is not None


def test_the_dry_run_calls_no_model_and_writes_nothing(tmp_path):
    store = _store(tmp_path, [_claim("c_1"), _claim("c_2"), _claim("c_words", value=None)])

    def forbidden(*_args, **_kwargs):
        raise AssertionError("a dry run must not call a model")

    labeler = EstimateLabeler(JsonChat("k", post=forbidden), "openai/gpt-6-luna",
                              "anthropic/claude-haiku-5.5", "openai/gpt-6.1-terra")
    plan = plan_labels(store, labeler, prices=None)
    assert plan["dry_run"] is True and plan["to_label"] == 2 and plan["already_labelled"] == 0
    assert plan["planned_calls"]["reviewer"] == 4
    assert plan["estimated_cost_usd"]["expected"] > 0
    assert not labels_dir(store).exists()


def test_the_dry_run_counts_only_what_is_left_to_do(tmp_path):
    store = _store(tmp_path, [_claim("c_1"), _claim("c_2")])
    run_labels(store, _Labeler())
    write_node(_claim("c_2", value=0.91), store / "claims" / "c_2.json")
    plan = plan_labels(store, _Labeler(), prices=None)
    assert plan["to_label"] == 1 and plan["already_labelled"] == 1


@pytest.mark.parametrize("value,ci,expected", [
    (0.84, [0.73, 0.97], True),            # value and a bound both appear
    (0.84, None, True),                    # no interval to check against
    (0.84, [0.50, 0.99], False),           # the value appears, but with a different interval
    (1.37, [1.02, 1.84], False),
])
def test_reported_in_the_abstract(value, ci, expected):
    assert abstract_reports(ABSTRACT, Finding(effect="HR", value=value, ci=ci)) is expected


def test_reported_in_the_abstract_is_unknown_without_an_abstract_or_a_number():
    assert abstract_reports(None, Finding(effect="HR", value=0.84)) is None
    assert abstract_reports("", Finding(effect="HR", value=0.84)) is None
    assert abstract_reports(ABSTRACT, Finding(direction="lower")) is None


def test_middle_dot_decimals_are_read_as_numbers():
    text = "hazard ratio 0·84 (95% CI 0·73–0·97)"
    assert abstract_reports(text, Finding(effect="HR", value=0.84, ci=[0.73, 0.97])) is True


def test_position_is_where_the_finding_itself_is_quoted():
    assert evidence_position(_claim("c_1", start=777)) == 777
    bare = Claim(claim_id="c_x", study_id="s_1", frame="PICO", population=Facet(label="p"),
                 intervention=Facet(label="i"), outcome=Facet(label="o"))
    assert evidence_position(bare) is None
