"""A project where only some studies have full text: every step counts what it really covers
and says what the rest wait for."""
import json

import pytest

from living_evidence.tools.extract.results import extract_results, waiting_for_full_text
from living_evidence.tools.fidelity.judge import FakeFidelityJudge
from living_evidence.tools.fidelity.run import run_fidelity
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Provenance
from living_evidence.tools.state.io import save_state
from living_evidence.tools.state.ledger import SCHEMA_VERSION, new_state
from living_evidence.tools.step_summary import STEPS, as_text, step_summary
from living_evidence.tools.synthesis.profile import load_profile
from living_evidence.tools.synthesis.synthesize import run_synthesis
from tests.test_synthesis_run import VOCAB, _Store

FOUND = "Thyroid cancer was rarer (HR 0.80; 95% CI 0.60-0.95)."
MISSED = FOUND + " In women it was HR 0.61 (95% CI 0.40-0.93)."


def change(store, study_id, **changes):
    path = store / "studies" / f"{study_id}.json"
    write_node(read_node(path).model_copy(update=changes), path)


def has_text(store, study_id, status="complete"):
    """The study's full text is in the project; with a `status`, it was extracted."""
    (store / "fulltext").mkdir(exist_ok=True)
    (store / "fulltext" / f"{study_id}.txt").write_text("# Title\n\nText.", encoding="utf-8")
    if status:
        change(store, study_id, provenance=Provenance(fetched="full-text"), extracted_schema_version=SCHEMA_VERSION,
               extraction_coverage={"coverage_status": status})


def build_partial(root):
    """Seven studies. s_1 to s_3 have findings, s_4 was read and gave none, s_5 is still to
    extract, and s_6 and s_7 have no full text."""
    s = _Store(root)
    save_state(new_state(str(s.root), now="2026-12-01T00:00:00+00:00"), s.root)
    for n in range(1, 8):
        s.study(f"s_{n}", body=MISSED if n == 2 else FOUND)
    for n in (1, 2, 3):
        s.finding(f"c_{n}", f"s_{n}", label={})
    for n in (1, 2, 3, 4):
        claims = [p.stem for p in (s.root / "claims").glob(f"c_{n}.json")]
        change(s.root, f"s_{n}", claims=claims)
        has_text(s.root, f"s_{n}")
    change(s.root, "s_4", body="No number here.")
    has_text(s.root, "s_5", status=None)
    (s.root / "first-authors.json").write_text(json.dumps(
        {"source": "PubMed", "authors": {str(n): name for n, name in enumerate(
            ("Alpha", "Beta", "Gamma", "Delta", "Eps", "Zeta", "Eta"), 1)}}))
    run_synthesis(s.root, load_profile(), VOCAB)
    return s.root


@pytest.fixture
def store(tmp_path):
    return build_partial(tmp_path / "demo")


def test_extract_counts_the_studies_it_read(store):
    said = step_summary(store, "extract")
    assert said["headline"] == "3 findings from 3 studies. 1 to extract. 2 studies wait for full text."
    assert [i["id"] for i in said["attention"]] == ["s_4"]                     # read, and nothing found
    assert "Delta 2025 (PMID 4): nothing was extracted" == said["attention"][0]["title"]
    totals = extract_results(store)["totals"]
    assert (totals["studies"], totals["with_findings"], totals["to_extract"], totals["waiting"]) == (7, 3, 1, 2)
    assert waiting_for_full_text(store) == 2


def test_an_extraction_that_did_not_finish_is_to_do_again(store):
    change(store, "s_3", extraction_coverage={"coverage_status": "partial"})
    assert step_summary(store, "extract")["headline"] == (
        "3 findings from 3 studies, 1 of them to extract again. 1 to extract. 2 studies wait for full text.")
    change(store, "s_5", extracted_schema_version=SCHEMA_VERSION, provenance=Provenance(fetched="full-text"),
           extraction_coverage={"coverage_status": "complete"})
    (store / "fulltext" / "s_7.txt").write_text("# Title\n\nText.", encoding="utf-8")
    change(store, "s_7", extracted_schema_version=SCHEMA_VERSION, provenance=Provenance(fetched="full-text"),
           extraction_coverage={"coverage_status": "complete"})
    assert step_summary(store, "extract")["headline"] == (
        "3 findings from 3 studies, 1 of them to extract again. 1 study waits for full text.")


def test_the_check_counts_only_what_it_compared(store):
    assert "4 studies not checked against the abstract yet." in step_summary(store, "extract")["lines"]
    run_fidelity(store, FakeFidelityJudge())
    said = step_summary(store, "extract")
    assert said["lines"][0] == "3 of 4 numeric results in the abstracts have a matching finding."
    assert not any("not checked" in line for line in said["lines"])
    assert "1 to extract. 2 studies wait for full text." in said["headline"]            # said once, there
    assert [i["id"] for i in said["attention"]] == ["s_2", "s_4"]       # s_4 gave no finding
    assert not any("PMID 6" in as_text(said) or "PMID 7" in as_text(said) for _ in [0])


@pytest.mark.parametrize("step", ["label", "synthesize", "dashboard", "refresh"])
def test_later_steps_say_what_still_waits_for_full_text(store, step):
    from living_evidence.tools.dashboard.build import build_dashboard
    build_dashboard(store)
    said = step_summary(store, step)
    assert "2 studies wait for full text." in said["lines"]
    if step == "dashboard":
        assert "from 3 studies" in " ".join(said["lines"])
    for n in (6, 7):
        has_text(store, f"s_{n}")
    assert not any("wait for full text" in line for line in step_summary(store, step)["lines"])


def test_with_every_full_text_nothing_waits(store):
    for n in (5, 6, 7):
        has_text(store, f"s_{n}")
    assert step_summary(store, "extract")["headline"] == "3 findings from 3 studies."


def test_a_study_read_by_hand_from_its_abstract_still_waits(store):
    """Adding one finding by hand is not reading the paper."""
    from living_evidence.tools.claims.added import add_finding
    add_finding(store, "s_6", passage=FOUND, effect="HR", value=0.8, low=0.6, high=0.95, outcome="thyroid cancer",
                intervention="GLP-1 RA use", comparator="DPP-4 inhibitor users", population="Adults with type 2 diabetes")
    assert waiting_for_full_text(store) == 2
    assert step_summary(store, "extract")["headline"] == (
        "4 findings from 4 studies. 1 to extract. 2 studies wait for full text.")
    run_fidelity(store, FakeFidelityJudge())
    assert "3 of 4 numeric results in the abstracts have a matching finding." in step_summary(store, "extract")["lines"]


# ---- labels ----

UNWANTED = ("In no question with several studies", "No main estimate affected", "Not extracted", "No findings")


@pytest.mark.parametrize("step", STEPS)
def test_a_label_says_something_to_act_on_and_explains_itself(store, step):
    if step == "extract":
        run_fidelity(store, FakeFidelityJudge())
    said = step_summary(store, step)
    for item in (said or {"attention": []})["attention"]:
        assert item["effect"] not in UNWANTED
        assert bool(item["effect"]) == bool(item["hint"]), item
        assert "\n" not in item["hint"] and len(item["hint"]) <= 170


def test_items_without_an_effect_stay_at_the_bottom(store):
    rows = step_summary(store, "fulltext")["attention"]
    assert [bool(i["effect"]) for i in rows] == sorted((bool(i["effect"]) for i in rows), reverse=True)
    assert all(not i["effect"] for i in rows)                                  # neither is in a question
    assert "[]" not in as_text(step_summary(store, "fulltext"))
