from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import (
    CanonicalQuestion, Claim, Facet, Finding, QuestionKey, Study, StudySystem, VenueType,
)
from living_evidence.tools.state.io import save_state
from living_evidence.tools.state.ledger import new_state
from living_evidence.webapp.app import create_app

NOW = "2026-07-16T00:00:00+00:00"


@pytest.fixture
def app_client(tmp_path):
    stores_root = tmp_path / "stores"
    config_path = tmp_path / "config.json"
    app = create_app(stores_root=str(stores_root), config_path=str(config_path))
    return TestClient(app), stores_root, config_path


def seed_store(store: Path):
    """Same shape as the CLI tests' `_seed`: one study, one claim, two
    canonical questions, and a fresh ledger -- enough for mismatch/
    canonicalize/dashboard to run against."""
    for d in ("studies", "claims", "canonical_question"):
        (store / d).mkdir(parents=True)
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                     study_type="primary", title="S1"), store / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="i"), outcome=Facet(label="o"),
                     population=Facet(label="p"),
                     finding=Finding(direction="increase")),
               store / "claims" / "c_1.json")
    for qid in ("q_a", "q_b"):
        write_node(CanonicalQuestion(question_id=qid,
            key=QuestionKey(population=None, intervention=None, comparator=None,
                            outcome=None, study_system=StudySystem("human")),
            label=qid, status="provisional", answered_by=["c_1"]),
            store / "canonical_question" / f"{qid}.json")
    save_state(new_state(str(store), now=NOW), store)


def restore(client, phase, version, slug="demo"):
    """Restore a backup from the page and wait for it."""
    done = client.post(f"/store/{slug}/saved/{phase}.{version}/restore", data={"confirm": "yes"},
                       follow_redirects=False)
    client.app.state.jobs.wait(slug)
    return done
