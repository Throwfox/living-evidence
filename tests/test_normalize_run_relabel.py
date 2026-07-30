import json
from living_evidence.tools.pipeline.normalize_run import run_normalize
from living_evidence.tools.normalize.normalizer import FakeNormalizer
from living_evidence.tools.review.reviews_io import reviews_path
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Claim, Facet


def test_relabel_reprojects_and_recodes_from_corrected_label(tmp_path):
    # Pristine outcome facet: label "enrichment", already coded "C_enr".
    # Overlay relabels it to "decreased". After run_normalize the pristine node
    # must carry label "decreased" and a freshly-resolved code for "decreased".
    (tmp_path / "claims").mkdir()
    vroot = tmp_path / "vocab"; vroot.mkdir()
    (vroot / "outcomes.json").write_text(json.dumps([
        {"code": "C_enr", "label": "enrichment", "synonyms": ["enrichment"], "status": "validated"},
        {"code": "C_dec", "label": "decreased", "synonyms": ["decreased"], "status": "validated"}]),
        encoding="utf-8")
    (vroot / "interventions.json").write_text(
        '[{"code":"glp1-ra","label":"GLP-1 RA","synonyms":["GLP-1 RA"],"status":"validated"}]',
        encoding="utf-8")
    (vroot / "populations.json").write_text(
        '[{"code":"t2d","label":"T2D","synonyms":["T2D"],"status":"validated"}]', encoding="utf-8")
    (vroot / "comparators.json").write_text("[]", encoding="utf-8")

    claim = Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                  intervention=Facet(label="GLP-1 RA"),
                  outcome=Facet(label="enrichment", code="C_enr"),
                  population=Facet(label="T2D"), code_status="validated", content_key="ck_1")
    write_node(claim, tmp_path / "claims" / "c_1.json")

    rp = reviews_path(tmp_path, tmp_path.name)
    rp.parent.mkdir(parents=True, exist_ok=True)
    rp.write_text(json.dumps({"claims": {"ck_1": {
        "verdict": "approve",
        "field_corrections": {"outcome.label": {
            "text": "decreased", "was": "enrichment"}}}}}))

    run_normalize(tmp_path, FakeNormalizer(), vocab_root=vroot)

    c = read_node(tmp_path / "claims" / "c_1.json")
    assert c.outcome.label == "decreased"        # projection wrote the relabel onto pristine
    assert c.outcome.code == "C_dec"             # re-coded from the corrected label
    # overlay (the lineage record) is untouched by normalize
    saved = json.loads(rp.read_text(encoding="utf-8"))
    assert saved["claims"]["ck_1"]["field_corrections"]["outcome.label"]["was"] == "enrichment"
