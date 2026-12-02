"""Coding one label against the vocabulary: split, retrieve, two models pick, a third settles."""
import json

from living_evidence.agent.concept_coder import ConceptCoder
from living_evidence.agent.json_chat import JsonChat

THYROID = {"concept_id": 2, "name": "Malignant tumor of thyroid gland", "vocab": "SNOMED",
           "code": "363478007", "class": "Disorder", "parents": ["Malignant neoplastic disease"]}
CANCER = {"concept_id": 1, "name": "Malignant neoplastic disease", "vocab": "SNOMED",
          "code": "363346000", "class": "Disorder", "parents": []}


class _Index:
    def __init__(self, found=(THYROID, CANCER)):
        self.found = list(found)
        self.asked = []

    def candidates(self, term, facet, concept_type, k=8):
        self.asked.append((term, facet, concept_type))
        return self.found


def _coder(answers, index=None):
    """`answers` maps (model, 'split' | 'pick' | 'judge') to a reply dict or an exception."""
    calls = []

    def post(url, headers, body):
        payload = json.loads(body)
        system = payload["messages"][0]["content"]
        kind = ("judge" if "Two reviewers disagreed" in system
                else "pick" if "CANDIDATES" in payload["messages"][1]["content"] else "split")
        calls.append((payload["model"], kind))
        answer = answers[(payload["model"], kind)]
        if isinstance(answer, Exception):
            raise answer
        return json.dumps({"choices": [{"message": {"content": json.dumps(answer)},
                                        "finish_reason": "stop"}]}).encode()

    chat = JsonChat("k", post=post, sleep=lambda _s: None, max_attempts=1)
    index = index or _Index()
    return ConceptCoder(chat, index, "m/a", "m/b", "m/judge", topic="a topic"), calls, index


SPLIT = {"core_terms": ["malignant neoplasm of thyroid gland"], "concept_type": "condition",
         "negated": False}


def test_agreeing_models_code_the_label_without_a_judge():
    coder, calls, index = _coder({("m/a", "split"): SPLIT, ("m/b", "split"): SPLIT,
                                  ("m/a", "pick"): {"concept_ids": [2]},
                                  ("m/b", "pick"): {"concept_ids": [2]}})
    code = coder.code("outcome", "Thyroid cancer incidence")
    assert code.concept_ids == [2] and code.status == "coded" and code.agreement == "agreed"
    assert code.concept_type == "condition" and not code.negated
    assert ("m/judge", "judge") not in calls
    assert index.asked == [("malignant neoplasm of thyroid gland", "outcome", "condition")]


def test_a_disagreement_goes_to_the_judge():
    coder, calls, _ = _coder({("m/a", "split"): SPLIT, ("m/b", "split"): SPLIT,
                              ("m/a", "pick"): {"concept_ids": [2]},
                              ("m/b", "pick"): {"concept_ids": [1]},
                              ("m/judge", "judge"): {"concept_ids": [2]}})
    code = coder.code("outcome", "Thyroid cancer incidence")
    assert code.concept_ids == [2] and code.agreement == "judged" and ("m/judge", "judge") in calls


def test_an_identifier_that_was_not_offered_is_never_accepted():
    coder, _, _ = _coder({("m/a", "split"): SPLIT, ("m/b", "split"): SPLIT,
                          ("m/a", "pick"): {"concept_ids": [999]},
                          ("m/b", "pick"): {"concept_ids": [999]},
                          ("m/judge", "judge"): {"concept_ids": [999]}})
    code = coder.code("outcome", "Thyroid cancer incidence")
    assert code.concept_ids == [] and code.status == "failed"


def test_a_non_use_arm_is_coded_as_the_drug_not_used():
    split = {"core_terms": ["glucagon-like peptide-1 receptor agonist"],
             "concept_type": "non_use", "negated": True}
    glp1 = {"concept_id": 5, "name": "GLP-1 analogues", "vocab": "ATC", "code": "A10BJ",
            "class": "ATC 4th", "parents": []}
    coder, _, _ = _coder({("m/a", "split"): split, ("m/b", "split"): split,
                          ("m/a", "pick"): {"concept_ids": [5]},
                          ("m/b", "pick"): {"concept_ids": [5]}}, index=_Index([glp1]))
    code = coder.code("comparator", "Non-users of GLP-1 RA")
    assert code.concept_ids == [5] and code.negated and code.concept_type == "non_use"


def test_placebo_and_usual_care_need_no_concept():
    split = {"core_terms": [], "concept_type": "placebo", "negated": False}
    coder, calls, index = _coder({("m/a", "split"): split, ("m/b", "split"): split})
    code = coder.code("comparator", "Placebo")
    assert code.status == "coded" and code.concept_type == "placebo" and code.concept_ids == []
    assert index.asked == [] and all(kind == "split" for _, kind in calls)


def test_a_label_that_names_no_concept_is_left_unspecified():
    split = {"core_terms": [], "concept_type": "unspecified", "negated": False}
    coder, _, _ = _coder({("m/a", "split"): split, ("m/b", "split"): split})
    assert coder.code("population", "Matched cohort").status == "unspecified"


def test_no_candidates_means_nothing_fits():
    coder, calls, _ = _coder({("m/a", "split"): SPLIT, ("m/b", "split"): SPLIT}, index=_Index([]))
    code = coder.code("outcome", "Thyroid cancer incidence")
    assert code.status == "none_fits" and all(kind == "split" for _, kind in calls)


def test_both_models_agreeing_that_nothing_fits_is_respected():
    none = {"concept_ids": [], "none_fits": True}
    coder, _, _ = _coder({("m/a", "split"): SPLIT, ("m/b", "split"): SPLIT,
                          ("m/a", "pick"): none, ("m/b", "pick"): none})
    assert coder.code("outcome", "Thyroid cancer incidence").status == "none_fits"


def test_the_two_splits_are_merged():
    other = {"core_terms": ["thyroid cancer"], "concept_type": "condition", "negated": False}
    coder, _, index = _coder({("m/a", "split"): SPLIT, ("m/b", "split"): other,
                              ("m/a", "pick"): {"concept_ids": [2]},
                              ("m/b", "pick"): {"concept_ids": [2]}})
    coder.code("outcome", "Thyroid cancer incidence")
    assert [term for term, _, _ in index.asked] == ["malignant neoplasm of thyroid gland",
                                                   "thyroid cancer"]


def test_split_failure_of_both_models_fails_the_label():
    coder, _, _ = _coder({("m/a", "split"): OSError("down"), ("m/b", "split"): OSError("down")})
    assert coder.code("outcome", "Thyroid cancer incidence").status == "failed"


def test_the_topic_comes_from_the_project_not_from_the_prompt():
    seen = []

    def post(url, headers, body):
        seen.append(json.loads(body)["messages"])
        return json.dumps({"choices": [{"message": {"content": json.dumps(SPLIT)},
                                        "finish_reason": "stop"}]}).encode()

    chat = JsonChat("k", post=post, sleep=lambda _s: None, max_attempts=1)
    ConceptCoder(chat, _Index([]), "m/a", "m/b", "m/judge", topic="fracture risk").code(
        "outcome", "Hip fracture")
    system, user = seen[0][0]["content"], seen[0][1]["content"]
    assert "TOPIC: fracture risk" in user
    # The pilot's prompt said what its studies were about; this one must not.
    assert "studies of GLP-1" not in system and "TOPIC line" in system
