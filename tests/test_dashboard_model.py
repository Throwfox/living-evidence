"""The dashboard's view model: its numbers are the grouping's, its addresses stay put, and
each estimate comes with what a reader has to know about it."""
import json
from pathlib import Path

import pytest

from living_evidence.tools.dashboard.model import (
    ANY, EVERY, SAME_WITH_ROLLUP, build_model, list_counts, listed, question_by_address, several_studies)
from living_evidence.tools.dashboard.networks import data_networks
from living_evidence.tools.dashboard.wording import excerpt, group_name, number, question_slug, slug_hash
from tests.dashboard_stores import drugs_store, questions_store, several_store

STORES = Path(__file__).resolve().parents[1] / "stores"
KINDS = ("HR", "RR", "OR", "IRR")


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    return questions_store(tmp_path_factory.mktemp("questions"))


@pytest.fixture(scope="module")
def model(store):
    return build_model(store)


@pytest.fixture(scope="module")
def drugs(tmp_path_factory):
    return build_model(drugs_store(tmp_path_factory.mktemp("drugs")))


def _question(model, outcome, index="GLP-1 RAs"):
    return next(q for q in model["questions"] if q["outcome"].lower() == outcome and q["index"] == index and q["level"] == "class")


def _row(model, question, claim_id):
    return next(r for r in question["rows"] if r["estimate"] == claim_id)


# ---- the numbers are the grouping's ----

def _as_grouped(synthesis):
    """What Group by question wrote, question by question: studies, studies per kind of ratio
    and the estimate picked for each study."""
    found = {}
    for q in synthesis["questions"]:
        picks = {(row["study_id"], pick["family"]): pick["primary"] for row in q["studies"] for pick in row["picks"]}
        found["|".join(q["key"].values())] = (q["n_studies"], {k: n for k, n in q["by_family"].items() if n}, picks)
    return found


def _as_shown(model):
    ids = [s["id"] for s in model["studies"]]
    found = {}
    for q in model["questions"]:
        if q["level"] == "class":
            picks = {(ids[r["study"]], r["kind"]): r["estimate"] for r in q["rows"] if r["picked"]}
            found["|".join(q["key"].values())] = (q["n_studies"], q["kinds"], picks)
    return found


def _check_against_the_grouping(synthesis, model):
    assert _as_shown(model) == _as_grouped(synthesis)
    for q in model["questions"]:
        for kind, (low, high) in q["ranges"].items():
            shown = [model["estimates"][r["estimate"]]["value"] for r in q["rows"] if r["picked"] and r["kind"] == kind]
            assert (low, high) == (min(shown), max(shown))
    for claim_id, estimate in model["estimates"].items():
        kept = synthesis["estimates"][claim_id]
        assert estimate["value"] == kept.get("value") and [estimate["low"], estimate["high"]] == (kept.get("interval") or [None, None])
    counts, best = synthesis["counts"], [max(q["by_family"].values(), default=0) for q in synthesis["questions"]]
    assert model["counts"]["questions"] == counts["questions"] == len(best)
    assert model["counts"]["several"] == counts["multi_study_questions"] == sum(n > 1 for n in best)
    assert model["counts"]["in_questions"] == counts["in_questions"] and model["counts"]["findings"] == counts["findings"]
    # The drug list "any" splits the class's own questions into four parts that never overlap.
    index = next(k for k, v in synthesis["labels"]["class"].items() if v == synthesis["profile"]["index"])
    own = [(q["key"]["index_class"].split("+"), max(q["by_family"].values(), default=0)) for q in synthesis["questions"]]
    main = [n for parts, n in own if parts == [index]]
    assert len(listed(model)) == sum(n > 1 for n in main)
    assert list_counts(model) == {"several": sum(n > 1 for n in main), "single": sum(n == 1 for n in main), "no_ratio": sum(n == 0 for n in main),
                                  "mixed": sum(n > 1 for parts, n in own if index in parts and len(parts) > 1)}
    # Whatever the drug, the same function counts the questions Group by question made.
    assert list_counts(model, EVERY) == {"several": counts["multi_study_questions"], "single": sum(n == 1 for n in best),
                                         "no_ratio": sum(n == 0 for n in best), "mixed": 0}


def test_every_count_and_estimate_matches_the_grouping(store, model):
    _check_against_the_grouping(json.loads((store / "synthesis" / "synthesis.json").read_text(encoding="utf-8")), model)


@pytest.mark.smoke
def test_the_projects_on_this_computer_match_their_grouping():
    """The same check on real projects; skipped where there are none."""
    checked = 0
    for path in sorted(STORES.glob("*/synthesis/synthesis.json")):
        model = build_model(path.parents[1])
        if model is not None:
            _check_against_the_grouping(json.loads(path.read_text(encoding="utf-8")), model)
            checked += 1
    if not checked:
        pytest.skip("no project with question groups on this computer")


def test_the_four_lists_of_questions(model):
    titles = lambda **more: [q["title"] for q in listed(model, **more)]                   # noqa: E731
    assert titles() == ["Thyroid cancer with GLP-1 RAs vs DPP-4 inhibitors"]
    assert list_counts(model) == {"several": 1, "single": 1, "no_ratio": 1, "mixed": 0}
    assert set(titles(single=True)) - set(titles()) == {"Malignant tumor of adrenal gland with GLP-1 RAs vs DPP-4 inhibitors"}
    assert set(titles(no_ratio=True)) - set(titles()) == {"Breast cancer with GLP-1 RAs vs DPP-4 inhibitors"}


def test_questions_with_several_studies_are_told_apart_by_what_the_index_shows_first(tmp_path, model):
    store = several_store(tmp_path)
    several = build_model(store)
    _check_against_the_grouping(json.loads((store / "synthesis" / "synthesis.json").read_text(encoding="utf-8")), several)
    assert list_counts(several, EVERY)["several"] == 3 and list_counts(several)["several"] == list_counts(several)["mixed"] == 1
    assert several_studies(several) == "3 with several studies; 1 of them about GLP-1 RAs alone, shown first on the dashboard"
    # Nothing to tell apart: the index shows them all.
    assert several_studies(model) == "1 with several studies, shown first on the dashboard"
    others = {**several, "questions": [q for q in several["questions"] if q["lists"].get(ANY) != "main"]}
    assert several_studies(others) == "2 with several studies; none of them about GLP-1 RAs alone"
    assert several_studies({**several, "questions": []}) == "none with several studies"


def test_single_drugs_tirzepatide_and_mixtures_have_their_own_lists(drugs):
    def names(drug, **more):
        return {(q["index"], q["n_studies"]) for q in listed(drugs, drug, single=True, no_ratio=True, **more)}
    # Two studies of the class and two of semaglutide answer the class's question.
    assert ("GLP-1 RAs", 4) in names(ANY) and not any("tirzepatide" in index for index, _ in names(ANY))
    assert ("GLP-1 RAs including tirzepatide", 6) in names(SAME_WITH_ROLLUP)
    assert names("semaglutide") == {("semaglutide", 2)} and names("tirzepatide") == {("tirzepatide", 1)}
    assert {index for index, _ in names(ANY, mixed=True) - names(ANY)} == {
        "GLP-1 RAs + tirzepatide", "biguanides (metformin) + GLP-1 RAs"}


# ---- addresses ----

def test_an_address_stays_the_same_whatever_else_changes(store, model):
    again = build_model(store)
    assert [q["slug"] for q in again["questions"]] == [q["slug"] for q in model["questions"]]
    assert len({q["hash"] for q in model["questions"]}) == len(model["questions"]) == len({q["slug"] for q in model["questions"]})
    key = {"population": "t2d", "index_class": "102", "comparator_class": "103", "outcome": "thyroid", "outcome_type": "new"}
    first, reworded = question_slug(key, "Thyroid cancer"), question_slug(key, "Cancer of the thyroid")
    assert first == question_slug(dict(key), "Thyroid cancer") and slug_hash(first) == slug_hash(reworded)
    assert slug_hash(first) != slug_hash(question_slug({**key, "outcome": "breast"}, "Thyroid cancer"))
    # If this fails, the way addresses are made has changed, and with it every published link.
    assert first == "thyroid-cancer-0ee18ada"


def test_an_older_address_of_a_question_still_finds_it(model):
    question = _question(model, "thyroid cancer")
    assert question_by_address(model, question["slug"]) is question
    assert question_by_address(model, "older-words-" + question["hash"]) is question
    assert question_by_address(model, "nothing-0000dead") is None and question_by_address(model, "") is None


# ---- what is said about an estimate ----

def test_each_study_gives_one_estimate_and_says_why_it_was_picked(model):
    question = _question(model, "thyroid cancer")
    picked = [r["estimate"] for r in question["rows"] if r["picked"]]
    assert sorted(picked) == ["c_main", "c_or", "c_sema", "c_two"] and question["kinds"] == {"HR": 3, "OR": 1}
    main = _row(model, question, "c_main")
    assert main["why"] == "analysis_type" and main["among"] == 3
    assert {r["estimate"] for r in question["rows"] if not r["picked"]} == {"c_sens", "c_women"}


def test_labels_say_what_limits_an_estimate(model):
    question = _question(model, "thyroid cancer")
    labels = {r["estimate"]: [label["text"] for label in r["labels"]] for r in question["rows"]}
    assert labels["c_main"] == [] and labels["c_sema"] == ["Single drug: semaglutide"]
    assert "Unadjusted" in labels["c_two"] and labels["c_women"] == ["Subgroup: women"]


def test_a_part_of_the_population_named_by_hand_becomes_a_label(tmp_path):
    """A recorded correction of who an estimate is for changes the label, not the number."""
    from living_evidence.tools.review.reviews_io import record_verdict
    store = questions_store(tmp_path)
    before = build_model(store)
    record_verdict(store, store.name, "rkv_c_main", "approve", kind="estimate", note="Table 2 says so", corrections={
        "estimate_attributes.analysis_population": "Patients without cirrhosis at baseline"})
    after = build_model(store)
    row = _row(after, _question(after, "thyroid cancer"), "c_main")
    assert [label["text"] for label in row["labels"]] == ["Subgroup: without cirrhosis at baseline"]
    assert after["estimates"]["c_main"]["value"] == before["estimates"]["c_main"]["value"]
    assert after["counts"] == before["counts"] and not after["project"]["stale"]


def test_the_abstract_is_compared_with_the_number_not_judged(model):
    estimates = model["estimates"]
    assert estimates["c_main"]["abstract"] == {
        "status": "same", "quote": "Risk was lower (HR 0.80 vs. 1, 95% CI 0.60 to 0.95)."}
    assert estimates["c_sens"]["abstract"]["status"] == "not"
    assert estimates["c_two"]["abstract"] is None                          # no abstract saved


def test_where_a_number_comes_from(model):
    main, other = model["estimates"]["c_main"], model["estimates"]["c_two"]
    assert main["where"]["text"].startswith("Table 2") and "HR 0.80" in main["passage"] and main["passage_has_number"]
    assert not other["passage_has_number"]                                 # its passage is just "q"
    assert [s["n"] for s in main["sizes"]] == [1200, 3400] and main["total"] == 4600


def test_a_study_without_a_ratio_is_listed_with_what_it_reports(model):
    question = _question(model, "breast cancer")
    assert question["rows"] == [] and question["kinds"] == {} and question["n_studies"] == 2
    assert sorted(i for item in question["without"] for i in item["other"]) == ["c_rd5", "c_rd6"]


def test_a_project_without_question_groups_has_no_model(tmp_path):
    (tmp_path / "studies").mkdir()
    assert build_model(tmp_path) is None


# ---- words and numbers ----

@pytest.mark.parametrize("value, text", [(0.8, "0.80"), (1.005, "1.01"), (1.065, "1.07"), (-0.4, "-0.40"), (0, "0.00"), (12.35, "12.4"), (123.4, "123"), (0.004, "0.004"), (None, "—")])
def test_numbers_are_printed_like_ratios(value, text):
    assert number(value) == text


def test_an_excerpt_keeps_the_words_around_the_number():
    long = " ".join(f"word{i}" for i in range(40)) + " HR 0.80 (0.60–0.95) " + " ".join(f"more{i}" for i in range(40))
    short = excerpt(long, 20, 0.8)
    assert len(short.split()) <= 20 and "0.80" in short and short.startswith("…") and short.endswith("…")
    assert excerpt(long, 0, 0.8) == "" and excerpt("Short.", 20, 0.8) == "Short."


def test_a_group_is_named_without_its_boilerplate():
    assert group_name(None, "Patients without cirrhosis at baseline", None) == "without cirrhosis at baseline"


@pytest.mark.parametrize("text, networks", [
    ("TriNetX U.S. Collaborative Network", ["TriNetX"]), ("Global Collaborative Network", ["TriNetX"]),
    ("Optum Research Database (ORD)", ["Optum"]), ("Medicare and Optum Labs Data Warehouse", ["Medicare", "Optum"]),
    ("IBM-MarketScan", ["MarketScan"]), ("U.K. Clinical Practice Research Datalink (CPRD)", ["CPRD"]),
    ("Danish nationwide registries", ["the Danish registers"]), ("a single hospital", []), (None, [])])
def test_the_same_database_under_different_names(text, networks):
    assert data_networks(text) == networks
