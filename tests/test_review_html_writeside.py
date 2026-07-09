import json
from pathlib import Path
from living_evidence.tools.review.generate import generate_review_html
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Claim, Facet, Study, VenueType


def test_html_has_vocab_panel_and_vocab_edits_export(tmp_path, monkeypatch):
    (tmp_path / "claims").mkdir(); (tmp_path / "studies").mkdir()
    v = tmp_path / "vocab"; v.mkdir()
    (v / "outcomes.json").write_text(json.dumps(
        [{"code": "p1", "label": "Prov", "status": "provisional", "crosswalk": {}}]), encoding="utf-8")
    for d in ("populations", "interventions", "comparators"):
        (v / f"{d}.json").write_text("[]", encoding="utf-8")
    monkeypatch.setattr("living_evidence.tools.review.generate.VOCAB_ROOT", v)
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                     title="T", identifiers={"pmid": "1"}),
               tmp_path / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="i"), outcome=Facet(label="o", code="p1"),
                     population=Facet(label="p"), content_key="ck_1"),
               tmp_path / "claims" / "c_1.json")
    html = Path(generate_review_html(tmp_path, slug="glp1-cancer")).read_text(encoding="utf-8")
    assert "vocab-edits-" in html                    # second export artifact
    assert "vocabPanel" in html or "vocab-panel" in html
    assert "field_corrections" in html               # still emitted for finding.value/labels
    # the inert per-claim .code correction key must no longer be built
    assert "'.code'" not in html and '".code"' not in html and "+'.code'" not in html
