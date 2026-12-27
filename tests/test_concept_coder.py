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


GLP1_CLASS = {"concept_id": 5, "name": "GLP-1 analogues", "vocab": "ATC", "code": "A10BJ",
              "class": "ATC 4th", "parents": []}
OBESITY = {"concept_id": 7, "name": "Obesity", "vocab": "SNOMED", "code": "414916001",
           "class": "Disorder", "parents": []}


def test_a_split_answer_of_the_wrong_shape_counts_as_no_answer():
    coder, _, index = _coder({("m/a", "split"): {**SPLIT, "core_terms": True},
                              ("m/b", "split"): SPLIT,
                              ("m/a", "pick"): {"concept_ids": [2]},
                              ("m/b", "pick"): {"concept_ids": [2]}})
    code = coder.code("outcome", "Thyroid cancer incidence")
    assert code.status == "coded" and code.concept_ids == [2]
    assert [term for term, _, _ in index.asked] == ["malignant neoplasm of thyroid gland"]

    broken, _, _ = _coder({("m/a", "split"): {"core_terms": 3}, ("m/b", "split"): ["not", "an object"]})
    assert broken.code("outcome", "Thyroid cancer incidence").status == "failed"


def test_a_single_term_given_as_text_is_read_as_one_term():
    coder, _, index = _coder({("m/a", "split"): {**SPLIT, "core_terms": "thyroid cancer"},
                              ("m/b", "split"): {**SPLIT, "core_terms": "thyroid cancer"},
                              ("m/a", "pick"): {"concept_ids": [2]},
                              ("m/b", "pick"): {"concept_ids": [2]}})
    coder.code("outcome", "Thyroid cancer")
    assert [term for term, _, _ in index.asked] == ["thyroid cancer"]


def test_negation_is_read_only_from_a_true_value():
    users = {"core_terms": ["glucagon-like peptide-1 receptor agonist"],
             "concept_type": "drug_class", "negated": "false"}
    coder, _, _ = _coder({("m/a", "split"): users, ("m/b", "split"): {**users, "negated": False},
                          ("m/a", "pick"): {"concept_ids": [5]},
                          ("m/b", "pick"): {"concept_ids": [5]}},
                         index=_Index([GLP1_CLASS]))
    code = coder.code("intervention", "GLP-1 receptor agonist users")
    assert code.status == "coded" and code.negated is False


def test_models_that_disagree_on_non_use_leave_the_arm_uncoded():
    term = ["glucagon-like peptide-1 receptor agonist"]
    coder, calls, _ = _coder({
        ("m/a", "split"): {"core_terms": term, "concept_type": "non_use", "negated": True},
        ("m/b", "split"): {"core_terms": term, "concept_type": "drug_class", "negated": False}},
        index=_Index([GLP1_CLASS]))
    code = coder.code("comparator", "GLP-1 RA non-initiators or users")
    assert code.status == "disagreed" and code.concept_ids == []
    assert [kind for _, kind in calls] == ["split", "split"]          # nothing picked


def test_a_population_answer_that_negates_a_condition_is_not_used():
    coder, _, index = _coder({
        ("m/a", "split"): {"core_terms": ["obesity"], "concept_type": "condition", "negated": False},
        ("m/b", "split"): {"core_terms": ["obesity", "diabetes mellitus"],
                           "concept_type": "condition", "negated": True},
        ("m/a", "pick"): {"concept_ids": [7]}, ("m/b", "pick"): {"concept_ids": [7]}},
        index=_Index([OBESITY]))
    code = coder.code("population", "Adults with obesity without diabetes")
    assert code.status == "coded" and code.concept_ids == [7] and code.negated is False
    assert [term for term, _, _ in index.asked] == ["obesity"]

    only_absent, _, _ = _coder({
        ("m/a", "split"): {"core_terms": ["diabetes mellitus"], "concept_type": "condition", "negated": True},
        ("m/b", "split"): {"core_terms": ["diabetes mellitus"], "concept_type": "condition", "negated": True}})
    assert only_absent.code("population", "People without diabetes").status == "unspecified"


def test_the_split_prompt_keeps_absent_conditions_out_of_a_population():
    from living_evidence.agent.concept_coder import SPLIT_SYSTEM, SPLIT_VERSION
    assert "population_detail" in SPLIT_SYSTEM and "NOT have" in SPLIT_SYSTEM
    assert SPLIT_VERSION != "split-v2"          # the instruction changed, so the cache key did


def test_the_pick_prompt_asks_for_every_drug_a_label_names_as_alternatives():
    from living_evidence.agent.concept_coder import PICK_SYSTEM, PICK_VERSION
    assert "alternatives" in PICK_SYSTEM and "insulin or metformin" in PICK_SYSTEM
    assert "choose a concept for each" in PICK_SYSTEM
    assert PICK_VERSION != "pick-v2"            # the instruction changed, so the cache key did


class _TermIndex:
    """Candidates by search term, as the vocabulary index would return them."""

    def __init__(self, by_term):
        self.by_term = by_term
        self.asked = []

    def candidates(self, term, facet, concept_type, k=8):
        self.asked.append(term)
        return self.by_term.get(term, [])[:k]


def _drug(concept_id, name):
    return {"concept_id": concept_id, "name": name, "vocab": "ATC", "code": f"X{concept_id}",
            "class": "ATC 4th", "parents": []}


def test_the_members_a_split_lists_are_searched_as_well():
    index = _TermIndex({"insulin or metformin": [_drug(6809, "metformin")],
                        "insulin": [_drug(5856, "insulin")], "metformin": [_drug(6809, "metformin")]})
    split = {"core_terms": ["insulin or metformin"], "concept_type": "composite", "negated": False,
             "qualifiers": {"members": ["insulin", "metformin"]}}
    coder, calls, _ = _coder({("m/a", "split"): split, ("m/b", "split"): split,
                              ("m/a", "pick"): {"concept_ids": [5856, 6809]},
                              ("m/b", "pick"): {"concept_ids": [5856, 6809]}}, index=index)
    code = coder.code("comparator", "Insulin or metformin use")
    assert index.asked == ["insulin or metformin", "insulin", "metformin"]
    assert code.concept_ids == [5856, 6809]


def test_every_term_gets_its_best_candidates_offered():
    # A vague first term with many matches must not crowd out the others.
    vague = [_drug(100 + i, f"unrelated class {i}") for i in range(16)]
    index = _TermIndex({"antidiabetic drug classes": vague,
                        "sglt2 inhibitor": [_drug(1, "SGLT2 inhibitors")],
                        "dpp-4 inhibitor": [_drug(2, "DPP-4 inhibitors")],
                        "sulfonylurea": [_drug(3, "Sulfonylureas")]})
    split = {"core_terms": ["antidiabetic drug classes"], "concept_type": "composite", "negated": False,
             "qualifiers": {"members": ["sglt2 inhibitor", "dpp-4 inhibitor", "sulfonylurea"]}}
    offered = []

    def post(url, headers, body):
        payload = json.loads(body)
        user = payload["messages"][1]["content"]
        if "CANDIDATES" in user:
            offered.append(user)
            answer = {"concept_ids": [1, 2, 3]}
        else:
            answer = split
        return json.dumps({"choices": [{"message": {"content": json.dumps(answer)},
                                        "finish_reason": "stop"}]}).encode()

    chat = JsonChat("k", post=post, sleep=lambda _s: None, max_attempts=1)
    code = ConceptCoder(chat, index, "m/a", "m/b", "m/judge", topic="t").code(
        "comparator", "SGLT2 inhibitor, DPP-4 inhibitor, or sulfonylurea")
    assert all(f"id={i} " in offered[0] for i in (1, 2, 3))
    assert code.concept_ids == [1, 2, 3]


# --- the judge's question (judge-v4) ------------------------------------------

def _judge_question(label, pick_a, pick_b):
    """The user message the judge receives when the two reviewers answer pick_a and pick_b."""
    asked = []

    def post(url, headers, body):
        payload = json.loads(body)
        system, user = payload["messages"][0]["content"], payload["messages"][1]["content"]
        if "Two reviewers disagreed" in system:
            asked.append(user)
            answer = {"concept_ids": [2]}
        elif "CANDIDATES" in user:
            answer = pick_a if payload["model"] == "m/a" else pick_b
        else:
            answer = SPLIT
        return json.dumps({"choices": [{"message": {"content": json.dumps(answer)},
                                        "finish_reason": "stop"}]}).encode()

    chat = JsonChat("k", post=post, sleep=lambda _s: None, max_attempts=1)
    ConceptCoder(chat, _Index(), "m/a", "m/b", "m/judge", topic="a topic").code("outcome", label)
    return asked[0]


def test_the_judge_sees_both_answers_unnamed_with_concept_names_and_reasons():
    a = {"concept_ids": [2], "reason": "thyroid cancer is the exact concept"}
    b = {"concept_ids": [], "none_fits": True, "reason": "no candidate fits"}
    question = _judge_question("Thyroid cancer incidence", a, b)
    lines = question.split("\n")[-2:]
    assert [line[:10] for line in lines] == ["ANSWER A: ", "ANSWER B: "]
    assert sorted(line[10:] for line in lines) == sorted([
        "id=2 Malignant tumor of thyroid gland | reason: thyroid cancer is the exact concept",
        "none of the candidates | reason: no candidate fits"])
    assert "Reviewer" not in question and "m/a" not in question and "m/b" not in question
    assert question == _judge_question("Thyroid cancer incidence", a, b)   # same label, same question


def test_which_answer_comes_first_does_not_follow_the_reviewer():
    a, b = {"concept_ids": [2]}, {"concept_ids": [1]}
    first = {_judge_question(f"Thyroid cancer, cohort {n}", a, b).split("\n")[-2] for n in range(12)}
    assert first == {"ANSWER A: id=2 Malignant tumor of thyroid gland",
                     "ANSWER A: id=1 Malignant neoplastic disease"}


def test_the_judge_has_its_own_prompt_version_so_saved_picks_stay_valid():
    from living_evidence.agent.concept_coder import (
        JUDGE_SYSTEM, JUDGE_VERSION, PICK_SYSTEM, PICK_VERSION,
    )
    assert JUDGE_VERSION != PICK_VERSION and PICK_VERSION == "pick-v3"
    assert JUDGE_SYSTEM.startswith(PICK_SYSTEM) and "What the code is for" in JUDGE_SYSTEM
