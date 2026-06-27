from pathlib import Path
from living_evidence.tools.review.generate import generate_review_html
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Claim, Facet, Study, VenueType


def test_payload_carries_facet_code_and_code_status(tmp_path):
    (tmp_path / "studies").mkdir(); (tmp_path / "claims").mkdir(); (tmp_path / "fulltext").mkdir()
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                     study_type="primary", title="T", body="x"), tmp_path / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="GLP-1 RA", code="glp1-ra"),
                     outcome=Facet(label="MACE", code="MACE"),
                     population=Facet(label="T2D", code="t2d"),
                     code_status="validated", content_key="ck_1"),
               tmp_path / "claims" / "c_1.json")
    out = generate_review_html(tmp_path, "demo")
    html = out.read_text(encoding="utf-8")
    assert '"code": "MACE"' in html or '"code":"MACE"' in html
    assert '"code": "glp1-ra"' in html or '"code":"glp1-ra"' in html
    assert '"code_status": "validated"' in html or '"code_status":"validated"' in html
