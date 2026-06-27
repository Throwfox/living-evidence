import json
from pathlib import Path
from living_evidence.tools.schema.mdio import read_node


def test_legacy_claim_without_code_fields_loads(tmp_path):
    legacy = {"node_type": "claim", "claim_id": "c_old", "study_id": "s_old", "frame": "PICO",
              "intervention": {"label": "GLP-1 RA"}, "outcome": {"label": "MACE"},
              "population": {"label": "T2D"}}
    p = tmp_path / "c_old.json"; p.write_text(json.dumps(legacy), encoding="utf-8")
    c = read_node(p)
    assert c.codes == {}
    assert c.code_status is None
    assert c.outcome_components == []
    assert c.outcome.code is None
