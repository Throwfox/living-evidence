import json
from pathlib import Path

from living_evidence.tools.schema.mdio import read_node


def test_legacy_claim_json_without_new_fields_loads(tmp_path: Path):
    # A claim node written before Tier 1 (no grade/rwe/code_list/extended estimand).
    legacy = {
        "node_type": "claim", "claim_id": "c_old", "study_id": "s_old", "frame": "PICO",
        "intervention": {"label": "GLP-1 RA"}, "outcome": {"label": "CRC"},
        "population": {"label": "T2D"},
        "grade_certainty": "low",   # old flat string still present
    }
    p = tmp_path / "c_old.json"
    p.write_text(json.dumps(legacy), encoding="utf-8")
    c = read_node(p)
    assert c.claim_id == "c_old"
    assert c.grade is None              # new structured field defaults
    assert c.grade_certainty == "low"   # legacy string preserved
    assert c.rwe is None
    assert c.outcome.code_list == []
    assert c.estimand is None


def test_legacy_study_json_without_synthesis_loads(tmp_path: Path):
    legacy = {"node_type": "study", "study_id": "s_old",
              "venue_type": "peer-reviewed-journal"}
    p = tmp_path / "s_old.json"
    p.write_text(json.dumps(legacy), encoding="utf-8")
    s = read_node(p)
    assert s.study_id == "s_old"
    assert s.synthesis is None
