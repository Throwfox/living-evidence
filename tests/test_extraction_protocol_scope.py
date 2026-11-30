"""Direct extraction API calls inherit the saved research scope unless overridden."""
import pytest

from living_evidence.tools.pipeline.extract_run import run_extract
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Study, VenueType
from living_evidence.tools.state.io import save_state
from living_evidence.tools.state.ledger import new_state, Picos, Protocol


@pytest.mark.parametrize("override", [None, "Explicit cardiovascular outcomes", ""])
def test_direct_extract_uses_non_cancer_protocol_and_preserves_explicit_override(
        tmp_path, override):
    saved_scope = "Drug A versus Drug B for kidney failure in adults with diabetes"
    state = new_state(str(tmp_path), now="2026-11-27T00:00:00+00:00")
    state.protocol = Protocol(
        research_question="Does Drug A reduce kidney failure?",
        picos=Picos(population="adults with diabetes", intervention="Drug A",
                    comparator="Drug B", outcome="kidney failure"),
        scope_string=saved_scope)
    # Older stores can have a protocol without a changed-at timestamp.
    assert state.protocol_changed_at is None
    save_state(state, tmp_path)
    (tmp_path / "studies").mkdir()
    (tmp_path / "fulltext").mkdir()
    study = Study(study_id="s_kidney0001", venue_type=VenueType.peer_reviewed_journal,
                  identifiers={"pmid": "40000001"}, title="Kidney outcomes")
    write_node(study, tmp_path / "studies" / f"{study.study_id}.json")
    source = "Adults with diabetes received Drug A or Drug B. Kidney failure: HR 0.82."
    (tmp_path / "fulltext" / f"{study.study_id}.txt").write_text(source)
    seen = []

    class Extractor:
        def extract(self, full_text, scope, title, study_type=None):
            seen.append(scope)
            return [{
                "population": {"label": "Adults with diabetes", "quote": "Adults with diabetes"},
                "intervention": {"label": "Drug A", "quote": "Drug A"},
                "comparator": {"label": "Drug B", "quote": "Drug B"},
                "outcome": {"label": "Kidney failure", "quote": "Kidney failure"},
                "finding": {"effect": "HR", "value": 0.82, "quote": "HR 0.82"},
                "claim_relevance": {"disposition": "protocol_specific", "reason": "matches scope"},
            }]

    result = run_extract(tmp_path, Extractor(), scope=override)
    expected = saved_scope if override is None else override
    assert result["studies_extracted"] == 1
    assert seen == [expected]
    claim = read_node(next((tmp_path / "claims").glob("c_*.json")))
    assert claim.relevance.judged_against == expected
