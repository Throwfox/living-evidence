"""A term's possible meanings, from what the models already answered."""
from living_evidence.agent.term_readings import possible_readings
from tests.test_synthesis_run import DPP4, VOCAB


class Index:
    concept = staticmethod(VOCAB.concept)

    @staticmethod
    def candidates(term, facet, kind):
        return [{"concept_id": DPP4, "name": "x"}, {"concept_id": 1, "name": "y"}] if term == "DPP-4 inhibitors" else []


def _said(*answers, judge=None):
    return {"judge": judge, "answers": [{"kind": k, "concept_ids": ids, "terms": terms} for k, ids, terms in answers]}


def test_two_kinds_of_arm_become_two_readings():
    found = possible_readings("comparator", _said(("non_use", None, []), ("drug_class", None, ["DPP-4 inhibitors"])), Index)
    assert [r[:2] for r in found] == [("non_use", []), ("concept", [DPP4])] and found[1][2]


def test_a_name_with_no_match_or_an_unknown_concept_is_no_reading():
    assert possible_readings("comparator", _said(("drug", None, ["mystery"]), ("drug", [], []), ("drug", [999999], [])), Index) == []
    assert possible_readings("comparator", _said(("drug", None, ["DPP-4 inhibitors", "mystery"])), Index) == []


def test_the_same_reading_is_offered_once_and_the_third_model_counts():
    found = possible_readings("comparator", _said(("drug", [DPP4], []), ("drug", [DPP4], []),
                                                  judge={"concept_ids": [DPP4]}), Index)
    assert len(found) == 1
    assert possible_readings("outcome", _said(("non_use", None, ["x"])), Index) == []
