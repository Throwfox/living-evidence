import json
from pathlib import Path

from living_evidence.tools.review.generate import generate_review_html
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import (
    Claim, Facet, Finding, GradeAssessment, RWEMethods, CountSet, Synthesis,
    Study, VenueType,
)


def test_payload_carries_grade_rwe_and_synthesis(tmp_path: Path):
    store = tmp_path
    (store / "studies").mkdir()
    (store / "claims").mkdir()
    (store / "fulltext").mkdir()
    s = Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
              study_type="synthesis", title="MA", body="text",
              synthesis=Synthesis(n_studies=9, databases=["MEDLINE"], model="random_effects"))
    write_node(s, store / "studies" / "s_1.json")
    c = Claim(claim_id="c_1", study_id="s_1", frame="PICO",
              intervention=Facet(label="GLP-1 RA"), outcome=Facet(label="CRC"),
              population=Facet(label="T2D"),
              finding=Finding(effect="HR", value=0.78, ci=[0.65, 0.94]),
              grade=GradeAssessment(overall_certainty="moderate", n_studies=7),
              grade_certainty="moderate",
              rwe=RWEMethods(data_source_name="Optum", counts=CountSet(n_events=310)))
    write_node(c, store / "claims" / "c_1.json")

    out = generate_review_html(store, "demo")
    html = out.read_text(encoding="utf-8")
    # The data payload is spliced as a single JSON object; assert the new keys/values
    # are present in the rendered file (escaped </ -> <\/ does not affect these).
    assert '"grade"' in html
    assert '"overall_certainty": "moderate"' in html or '"overall_certainty":"moderate"' in html
    assert '"synthesis"' in html
    assert "Optum" in html
    assert '"n_events": 310' in html or '"n_events":310' in html
