from pathlib import Path

from living_evidence.tools.schema.models import (
    CanonicalQuestion, Claim, Facet, Finding, QuestionKey, RWEMethods, Study, StudySystem, VenueType,
)
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.dashboard.build import assemble_payload, build_dashboard


def _store(tmp_path):
    for d in ("studies", "claims", "canonical_question"):
        (tmp_path / d).mkdir(parents=True)
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                     title="S1", study_type="primary"), tmp_path / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_primary", study_id="s_1", frame="PICO",
                     intervention=Facet(label="glp1", code="glp1-ra"),
                     outcome=Facet(label="cancer", code="cancer", is_primary=True),
                     population=Facet(label="adults", code="adults"),
                     finding=Finding(effect="HR", value=0.8, ci=[0.7, 0.95])),
               tmp_path / "claims" / "c_primary.json")
    write_node(Claim(claim_id="c_subgroup", study_id="s_1", frame="PICO",
                     intervention=Facet(label="glp1", code="glp1-ra"),
                     outcome=Facet(label="cancer", code="cancer"),
                     population=Facet(label="adults over 65", code="adults-65"),
                     rwe=RWEMethods(subgroup_analyses=["adults over 65"]),
                     finding=Finding(direction="lower")),
               tmp_path / "claims" / "c_subgroup.json")
    write_node(CanonicalQuestion(question_id="q_1", label="GLP-1 vs cancer",
                                 key=QuestionKey(population="adults", intervention="glp1-ra",
                                                 outcome="cancer", study_system=StudySystem.human),
                                 status="provisional", answered_by=["c_primary", "c_subgroup"]),
               tmp_path / "canonical_question" / "q_1.json")
    return tmp_path


def test_payload_includes_per_claim_role_and_question_link(tmp_path):
    store = _store(tmp_path)
    p = assemble_payload(store)
    by_id = {c["claim_id"]: c for c in p["claims"]}
    assert by_id["c_primary"]["role"] == "primary"
    assert by_id["c_primary"]["question_id"] == "q_1"
    assert by_id["c_primary"]["finding_summary"] == "HR 0.8 [0.7, 0.95]"
    assert by_id["c_subgroup"]["role"] == "subgroup"
    assert by_id["c_subgroup"]["finding_summary"] == "lower"


def test_dashboard_html_carries_claims_data_and_filter_ui(tmp_path):
    store = _store(tmp_path)
    res = build_dashboard(store)
    html = Path(res["path"]).read_text(encoding="utf-8")
    assert '"role":"primary"' in html or '"role": "primary"' in html or "c_primary" in html
    assert "roleFilterControl" in html
    assert "CLAIMS_BY_ID" in html
    assert "ROLE_COUNTS" in html
    assert 'r+" ("+ROLE_COUNTS[r]+")"' in html
