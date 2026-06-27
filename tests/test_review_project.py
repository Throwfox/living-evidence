import json
from living_evidence.tools.review.project import project_corrections
from living_evidence.tools.review.reviews_io import reviews_path
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Claim, Facet, Finding


def _store_with_relabel(tmp_path):
    (tmp_path / "claims").mkdir()
    claim = Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                  intervention=Facet(label="GLP-1 RA"),
                  outcome=Facet(label="enrichment", code="C_enr"),
                  population=Facet(label="T2D"),
                  finding=Finding(effect="OR", direction="increased"),
                  code_status="provisional", content_key="ck_1")
    write_node(claim, tmp_path / "claims" / "c_1.json")
    rp = reviews_path(tmp_path, tmp_path.name)   # slug == store dir name
    rp.parent.mkdir(parents=True, exist_ok=True)
    rp.write_text(json.dumps({"claims": {"ck_1": {
        "verdict": "approve",
        "field_corrections": {"outcome.label": {
            "text": "decreased", "was": "enrichment"}}}}}))
    return tmp_path


def test_project_writes_label_and_clears_code(tmp_path):
    store = _store_with_relabel(tmp_path)
    out = project_corrections(store)
    c = read_node(store / "claims" / "c_1.json")
    assert c.outcome.label == "decreased"
    assert c.outcome.code is None
    assert c.code_status is None
    assert out == {"claims_projected": 1, "fields_relabeled": 1, "codes_cleared": 1}


def test_project_is_idempotent(tmp_path):
    store = _store_with_relabel(tmp_path)
    project_corrections(store)
    out2 = project_corrections(store)            # second run: nothing left to change
    assert out2 == {"claims_projected": 0, "fields_relabeled": 0, "codes_cleared": 0}


def test_project_non_label_relabel_clears_no_code(tmp_path):
    (tmp_path / "claims").mkdir()
    claim = Claim(claim_id="c_2", study_id="s_1", frame="PICO",
                  intervention=Facet(label="GLP-1 RA"),
                  outcome=Facet(label="MACE", code="C_mace"), population=Facet(label="T2D"),
                  finding=Finding(effect="OR", direction="increased"), content_key="ck_2")
    write_node(claim, tmp_path / "claims" / "c_2.json")
    rp = reviews_path(tmp_path, tmp_path.name)
    rp.parent.mkdir(parents=True, exist_ok=True)
    rp.write_text(json.dumps({"claims": {"ck_2": {
        "field_corrections": {"finding.direction": {"text": "decreased", "was": "increased"}}}}}))
    out = project_corrections(tmp_path)
    c = read_node(tmp_path / "claims" / "c_2.json")
    assert c.finding.direction == "decreased"
    assert c.outcome.code == "C_mace"            # untouched
    assert out == {"claims_projected": 1, "fields_relabeled": 1, "codes_cleared": 0}


def test_project_no_overlay_is_noop(tmp_path):
    (tmp_path / "claims").mkdir()
    write_node(Claim(claim_id="c_3", study_id="s_1", frame="PICO",
                     intervention=Facet(label="GLP-1 RA"), outcome=Facet(label="MACE"),
                     population=Facet(label="T2D"), content_key="ck_3"),
               tmp_path / "claims" / "c_3.json")
    out = project_corrections(tmp_path)          # no reviews file at all
    assert out == {"claims_projected": 0, "fields_relabeled": 0, "codes_cleared": 0}
