"""End-to-end test for the `mismatch` CLI command: it builds the map.json
artifact, returns 0, and records the mismatch phase in the ledger."""
import json
from pathlib import Path

from living_evidence.tools.schema import cli
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import (
    CanonicalQuestion, QuestionKey, StudySystem, Claim, Facet, Finding, Study, VenueType,
)
from living_evidence.tools.state.ledger import new_state
from living_evidence.tools.state.io import save_state

NOW = "2026-06-18T00:00:00+00:00"


def _seed(store: Path):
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


def test_cli_mismatch_end_to_end(tmp_path, capsys):
    store = tmp_path / "store"
    _seed(store)

    rc = cli.main(["mismatch", "--store", str(store), "--threshold", "0.25"])
    assert rc == 0

    map_path = store / "mismatch" / "map.json"
    assert map_path.exists()
    data = json.loads(map_path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    assert set(("pairs", "clusters", "threshold", "eligible_questions",
                "excluded_questions", "comparable_pairs",
                "incomparable_pairs")) <= set(data)
    assert data["eligible_questions"] == 0
    assert len(data["excluded_questions"]) == 2

    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert set(("pairs", "clusters", "conflicting_clusters",
                "eligible_questions", "excluded_questions",
                "comparable_pairs", "incomparable_pairs")) <= set(out)
    assert out["excluded_questions"] == 2

    state = json.loads((store / "state.json").read_text(encoding="utf-8"))
    assert "mismatch" in state["phases"]
    assert state["phases"]["mismatch"]["status"] == "done"
