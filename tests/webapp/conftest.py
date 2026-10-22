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


@pytest.fixture(autouse=True)
def _no_pubmed_zero_hit_explainer(monkeypatch):
    """A Find run that gets 0 PubMed records would call the real zero-hit
    explainer (live esearch counts). Webapp tests stay offline; the tests of the
    explainer's wiring (test_find_diagnostics.py) install their own fake."""
    monkeypatch.setattr("living_evidence.tools.sources.pubmed_diagnose.explain_zero_hits",
                        lambda *a, **k: None)
