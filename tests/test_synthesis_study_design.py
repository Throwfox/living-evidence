"""The study-design fallback for direction: what a study's own findings, or its
abstract, say about which group is the reference."""
import json

import pytest

from living_evidence.agent.estimate_labeler import ModelLabel, StudyDesignLabeler
from living_evidence.agent.json_chat import JsonChat
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import (
    Claim, EstimateAttributes, Facet, Finding, Study,
)
from living_evidence.tools.synthesis.direction import wording_orientation
from living_evidence.tools.synthesis.label_run import run_labels
from living_evidence.tools.synthesis.labels import (
    StudyDesignLabel, read_study_label, write_study_label,
)

GLP1, DPP4 = "GLP-1 receptor agonist use", "DPP-4 inhibitor users"
ABSTRACT = "We compared GLP-1 receptor agonist users with DPP-4 inhibitor users (reference)."


@pytest.mark.parametrize("stated,label,expected", [
    ("as_listed", "as_listed", ("as_listed", False)),
    ("as_listed", "unclear", ("as_listed", False)),
    (None, "reversed", ("reversed", False)),
    (None, "unclear", (None, False)),
    (None, None, (None, False)),
    ("as_listed", "reversed", (None, True)),        # the two readings disagree
])
def test_wording_gives_a_direction_only_when_its_two_readings_do_not_disagree(
        stated, label, expected):
    assert wording_orientation(stated, label) == expected


def _claim(claim_id, *, stated=None, effect="HR", intervention=GLP1, comparator=DPP4):
    return Claim(
        claim_id=claim_id, study_id="s_1", frame="PICO", population=Facet(label="adults"),
        intervention=Facet(label=intervention),
        comparator=Facet(label=comparator) if comparator else None,
        outcome=Facet(label=f"cancer {claim_id}"),
        finding=Finding(effect=effect, value=0.9, ci=[0.8, 1.1], quote="HR 0.90 (0.80-1.10)"),
        estimate_attributes=EstimateAttributes(comparison_direction=stated))


def _store(tmp_path, claims):
    store = tmp_path / "store"
    (store / "studies").mkdir(parents=True)
    (store / "claims").mkdir()
    write_node(Study(study_id="s_1", venue_type="peer-reviewed-journal", title="T",
                     claims=[c.claim_id for c in claims]),
               store / "studies" / "s_1.json", body=ABSTRACT)
    for claim in claims:
        write_node(claim, store / "claims" / f"{claim.claim_id}.json")
    return store


class _ClaimLabeler:
    """Claim-level labeller whose reading of the quote is always 'unclear'."""

    def label(self, inputs):
        return ModelLabel(orientation="unclear", agreement="agreed", models=["a", "b"])

    def uncached_calls(self, inputs):
        return 2


class _StudyLabeler:
    def __init__(self, answer=DPP4):
        self.answer = answer
        self.calls = []

    def label(self, abstract, arms):
        self.calls.append((abstract, tuple(arms)))
        return self.answer, ["a", "b"]


def test_a_studys_own_stated_findings_name_its_reference_group_without_a_model(tmp_path):
    store = _store(tmp_path, [_claim("c_1", stated="GLP-1RA vs DPP-4i"),
                              _claim("c_2", stated="GLP-1RA vs DPP-4i"),
                              _claim("c_3")])                      # states no comparison
    study_labeler = _StudyLabeler()
    result = run_labels(store, _ClaimLabeler(), study_labeler=study_labeler)
    label = read_study_label(store, "s_1")
    assert label.stated_references == {DPP4: 2} and label.model_reference is None
    assert study_labeler.calls == [] and result["study_design"]["from_stated_findings"] == 1


def test_the_abstract_is_read_only_when_no_finding_settles_it(tmp_path):
    store = _store(tmp_path, [_claim("c_1"), _claim("c_2")])
    study_labeler = _StudyLabeler(answer=DPP4)
    result = run_labels(store, _ClaimLabeler(), study_labeler=study_labeler)
    label = read_study_label(store, "s_1")
    assert label.stated_references == {} and label.model_reference == DPP4
    assert study_labeler.calls == [(ABSTRACT, (DPP4, GLP1))]
    assert result["study_design"]["from_abstract"] == 1


def test_no_study_label_when_every_finding_states_its_comparison(tmp_path):
    store = _store(tmp_path, [_claim("c_1", stated="GLP-1RA vs DPP-4i")])
    study_labeler = _StudyLabeler()
    run_labels(store, _ClaimLabeler(), study_labeler=study_labeler)
    assert read_study_label(store, "s_1") is None and study_labeler.calls == []


def test_findings_that_are_not_ratios_or_have_no_comparator_do_not_count(tmp_path):
    store = _store(tmp_path, [_claim("c_rd", effect="RD"), _claim("c_single", comparator=None)])
    study_labeler = _StudyLabeler()
    run_labels(store, _ClaimLabeler(), study_labeler=study_labeler)
    assert read_study_label(store, "s_1") is None and study_labeler.calls == []


def test_an_abstract_that_does_not_say_leaves_the_reference_unknown(tmp_path):
    store = _store(tmp_path, [_claim("c_1")])
    run_labels(store, _ClaimLabeler(), study_labeler=_StudyLabeler(answer=None))
    assert read_study_label(store, "s_1").model_reference is None


def test_a_rerun_does_not_read_the_abstract_again(tmp_path):
    store = _store(tmp_path, [_claim("c_1")])
    run_labels(store, _ClaimLabeler(), study_labeler=_StudyLabeler())
    again = _StudyLabeler()
    run_labels(store, _ClaimLabeler(), study_labeler=again)
    assert again.calls == []


def test_study_label_round_trips(tmp_path):
    label = StudyDesignLabel(study_id="s_9", stated_references={"DPP-4i": 3})
    write_study_label(tmp_path, label)
    assert read_study_label(tmp_path, "s_9") == label
    assert read_study_label(tmp_path, "s_absent") is None


def _study_labeler(answers):
    def post(url, headers, body):
        answer = answers[json.loads(body)["model"]]
        return json.dumps({"choices": [{"message": {"content": json.dumps(answer)},
                                        "finish_reason": "stop"}]}).encode()
    chat = JsonChat("k", post=post, sleep=lambda _s: None, max_attempts=1)
    return StudyDesignLabeler(chat, "model/a", "model/b")


def test_the_reference_group_is_accepted_only_when_both_models_name_the_same_arm():
    agree = _study_labeler({"model/a": {"reference": DPP4}, "model/b": {"reference": DPP4}})
    assert agree.label(ABSTRACT, [DPP4, GLP1])[0] == DPP4
    differ = _study_labeler({"model/a": {"reference": DPP4}, "model/b": {"reference": GLP1}})
    assert differ.label(ABSTRACT, [DPP4, GLP1])[0] is None


def test_an_answer_that_is_not_one_of_the_arms_is_no_answer():
    invented = _study_labeler({"model/a": {"reference": "sulfonylureas"},
                               "model/b": {"reference": "sulfonylureas"}})
    assert invented.label(ABSTRACT, [DPP4, GLP1])[0] is None
    silent = _study_labeler({"model/a": {"reference": None}, "model/b": {"reference": None}})
    assert silent.label(ABSTRACT, [DPP4, GLP1])[0] is None


def test_a_model_outage_in_the_abstract_pass_is_not_stored_as_no_answer(tmp_path):
    from living_evidence.agent.estimate_labeler import LabelerUnreachable

    class _Down(_StudyLabeler):
        def label(self, abstract, arms):
            self.calls.append((abstract, tuple(arms)))
            raise LabelerUnreachable("down")

    store = _store(tmp_path, [_claim("c_1")])
    result = run_labels(store, _ClaimLabeler(), study_labeler=_Down())
    assert read_study_label(store, "s_1") is None
    assert result["study_design"]["abstract_failures"] == 1

    back_up = _StudyLabeler(answer=DPP4)
    run_labels(store, _ClaimLabeler(), study_labeler=back_up)
    assert len(back_up.calls) == 1 and read_study_label(store, "s_1").model_reference == DPP4


def test_the_study_labeler_reports_an_outage_instead_of_no_answer():
    from living_evidence.agent.estimate_labeler import LabelerUnreachable

    def post(url, headers, body):
        if json.loads(body)["model"] == "model/b":
            raise OSError("down")
        return json.dumps({"choices": [{"message": {"content": json.dumps({"reference": DPP4})},
                                        "finish_reason": "stop"}]}).encode()
    chat = JsonChat("k", post=post, sleep=lambda _s: None, max_attempts=1)
    with pytest.raises(LabelerUnreachable):
        StudyDesignLabeler(chat, "model/a", "model/b").label(ABSTRACT, [DPP4, GLP1])
