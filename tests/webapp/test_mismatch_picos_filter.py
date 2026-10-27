"""Mismatch page's "Filter by PICOS" mode: an alternative to clustering that
matches CanonicalQuestions directly against user-picked codes per PICO
component, skipping build_distance_map/build_clusters entirely."""
import json

from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import (
    CanonicalQuestion, Claim, Facet, QuestionKey, Study, StudySystem, VenueType,
)
from living_evidence.tools.state.io import save_state
from living_evidence.tools.state.ledger import new_state

NOW = "2026-07-23T00:00:00+00:00"


def _seed_with_picos(store):
    for d in ("studies", "claims", "canonical_question"):
        (store / d).mkdir(parents=True)
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                     study_type="primary", title="S1"), store / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     population=Facet(label="Type 2 diabetes", code="t2d"),
                     intervention=Facet(label="GLP-1 receptor agonist", code="glp1-ra"),
                     comparator=Facet(label="Non-user", code="non-user"),
                     outcome=Facet(label="MACE", code="mace")),
               store / "claims" / "c_1.json")
    write_node(CanonicalQuestion(question_id="q_a",
        key=QuestionKey(population="t2d", intervention="glp1-ra", comparator="non-user",
                        outcome="mace", study_system=StudySystem("human")),
        label="q_a", status="validated", answered_by=["c_1"]),
        store / "canonical_question" / "q_a.json")
    save_state(new_state(str(store), now=NOW), store)


def test_mismatch_page_shows_picos_checklists(app_client):
    client, stores_root, config_path = app_client
    store = stores_root / "demo"
    _seed_with_picos(store)

    r = client.get("/store/demo/mismatch")
    assert r.status_code == 200
    assert "Filter Canonical Questions by PICOS" in r.text
    assert "GLP-1 receptor agonist" in r.text  # intervention checklist option


def test_mismatch_filter_mode_returns_matching_questions(app_client):
    client, stores_root, config_path = app_client
    store = stores_root / "demo"
    _seed_with_picos(store)

    r = client.post("/store/demo/mismatch", data={"mode": "filter", "picos_intervention": "glp1-ra"})
    assert r.status_code == 200
    assert "Filtered questions" in r.text
    assert "1 match" in r.text
    assert (store / "mismatch" / "filter.json").exists()

    state = json.loads((store / "state.json").read_text(encoding="utf-8"))
    cps = [c for c in state["checkpoints"] if c["phase"] == "mismatch"]
    assert cps[-1]["config"]["mode"] == "filter"
    assert cps[-1]["config"]["criteria"]["intervention"] == ["glp1-ra"]


def test_mismatch_filter_mode_no_match_shows_empty_state(app_client):
    client, stores_root, config_path = app_client
    store = stores_root / "demo"
    _seed_with_picos(store)

    r = client.post("/store/demo/mismatch", data={"mode": "filter", "picos_intervention": "tirzepatide"})
    assert r.status_code == 200
    assert "Nothing matched" in r.text


def test_mismatch_cluster_mode_still_works_alongside_filter_mode(app_client):
    client, stores_root, config_path = app_client
    store = stores_root / "demo"
    _seed_with_picos(store)

    r = client.post("/store/demo/mismatch", data={"mode": "cluster", "threshold": "0.25"})
    assert r.status_code == 200
    assert (store / "mismatch" / "map.json").exists()
