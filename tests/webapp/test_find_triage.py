"""Find page triage: queued studies get accept/reject controls, accepted/
rejected studies are listed with an abstract preview."""
import json

from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Study, Verification, VenueType
from living_evidence.tools.state.io import save_state
from living_evidence.tools.state.ledger import new_state

NOW = "2026-07-16T00:00:00+00:00"


def _seed_with_queue(store, stores_root, slug="demo"):
    store.mkdir(parents=True, exist_ok=True)
    for d in ("_queue", "_rejected", "studies"):
        (store / d).mkdir()
    write_node(Study(study_id="s_q1", venue_type=VenueType.peer_reviewed_journal,
                     title="Queued paper", body="an abstract about GLP-1 and cancer",
                     verification=Verification(status="unverified", note="citation not found")),
               store / "_queue" / "s_q1.json")
    write_node(Study(study_id="s_r1", venue_type=VenueType.peer_reviewed_journal,
                     title="Rejected paper", body="an unrelated abstract"),
               store / "_rejected" / "s_r1.json")
    save_state(new_state(str(store), now=NOW), store)


def test_find_page_lists_queued_and_rejected_with_abstracts(app_client):
    client, stores_root, config_path = app_client
    store = stores_root / "demo"
    _seed_with_queue(store, stores_root)

    r = client.get("/store/demo/find")
    assert r.status_code == 200
    assert "Queued paper" in r.text
    assert "an abstract about GLP-1 and cancer" in r.text
    assert "citation not found" in r.text
    assert "Rejected paper" in r.text
    assert "an unrelated abstract" in r.text


def test_accept_queued_paper_moves_it_to_studies(app_client):
    client, stores_root, config_path = app_client
    store = stores_root / "demo"
    _seed_with_queue(store, stores_root)

    r = client.post("/store/demo/find/queue/accept", data={"study_id": "s_q1"}, follow_redirects=False)
    assert r.status_code == 303
    assert not (store / "_queue" / "s_q1.json").exists()
    assert (store / "studies" / "s_q1.json").exists()

    r = client.get("/store/demo/find")
    assert "Nothing queued right now" in r.text
    assert "Queued paper" in r.text  # now shows up under Accepted


def test_reject_queued_paper_moves_it_to_rejected(app_client):
    client, stores_root, config_path = app_client
    store = stores_root / "demo"
    _seed_with_queue(store, stores_root)

    r = client.post("/store/demo/find/queue/reject", data={"study_id": "s_q1"}, follow_redirects=False)
    assert r.status_code == 303
    assert not (store / "_queue" / "s_q1.json").exists()
    assert (store / "_rejected" / "s_q1.json").exists()


def test_accept_unknown_queued_study_404s(app_client):
    client, stores_root, config_path = app_client
    store = stores_root / "demo"
    _seed_with_queue(store, stores_root)

    r = client.post("/store/demo/find/queue/accept", data={"study_id": "nope"})
    assert r.status_code == 404


def test_find_page_shows_review_flags_on_queued_studies(app_client):
    client, stores_root, config_path = app_client
    store = stores_root / "demo"
    _seed_with_queue(store, stores_root)
    write_node(Study(study_id="s_q2", venue_type=VenueType.peer_reviewed_journal,
                     title="Flagged queued paper", body="abstract two",
                     verification=Verification(status="unverified", note="citation not found"),
                     needs_review=True, review_reasons=["low confidence (0.5)"]),
               store / "_queue" / "s_q2.json")

    page = client.get("/store/demo/find").text
    assert page.count("Flagged for review: low confidence (0.5)") == 1
    # the unflagged queued study (s_q1) gets no chip: exactly one chip on the page
    assert page.count("Flagged for review:") == 1
