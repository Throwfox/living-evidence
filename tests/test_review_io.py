import json
from living_evidence.tools.review.reviews_io import (
    import_reviews, reviews_path, parse_correction,
)
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Claim, Facet


def test_parse_correction_value_ci_note():
    assert parse_correction("2.50 ci 0.49-12.86 — per Table 3") == {
        "value": 2.5, "ci": [0.49, 12.86], "text": "2.50 ci 0.49-12.86", "note": "per Table 3"}


def test_parse_correction_value_only():
    assert parse_correction("0.82") == {"value": 0.82, "text": "0.82"}


def test_parse_correction_text_only_when_no_number():
    assert parse_correction("looks wrong, check figure 3") == {
        "text": "looks wrong, check figure 3"}


def test_parse_correction_text_with_note():
    assert parse_correction("decreased — per Fig 2B") == {
        "text": "decreased", "note": "per Fig 2B"}


def test_import_into_empty(tmp_path):
    export = tmp_path / "reviews-export.json"
    export.write_text(json.dumps({"claims": {"ck_a": {"verdict": "approve"}}}))
    out = import_reviews(tmp_path, export, slug="glp1-cancer")
    saved = json.loads(reviews_path(tmp_path, "glp1-cancer").read_text(encoding="utf-8"))
    assert saved["claims"]["ck_a"]["verdict"] == "approve"
    assert out["claims"] == 1 and out["studies"] == 0


def test_import_merges_without_clobber(tmp_path):
    rp = reviews_path(tmp_path, "glp1-cancer")
    rp.parent.mkdir(parents=True, exist_ok=True)
    rp.write_text(json.dumps({"claims": {"ck_a": {"verdict": "approve"}},
                              "studies": {"pmid:1": {"verdict": "reject"}}}))
    export = tmp_path / "e.json"
    export.write_text(json.dumps({"claims": {"ck_b": {"verdict": "flag"}}}))
    import_reviews(tmp_path, export, slug="glp1-cancer")
    saved = json.loads(rp.read_text(encoding="utf-8"))
    assert set(saved["claims"]) == {"ck_a", "ck_b"}
    assert saved["studies"]["pmid:1"]["verdict"] == "reject"


def test_reimport_updates_entry(tmp_path):
    e1 = tmp_path / "e1.json"; e1.write_text(json.dumps({"claims": {"ck_a": {"verdict": "flag"}}}))
    e2 = tmp_path / "e2.json"; e2.write_text(json.dumps({"claims": {"ck_a": {"verdict": "approve"}}}))
    import_reviews(tmp_path, e1, slug="glp1-cancer")
    import_reviews(tmp_path, e2, slug="glp1-cancer")
    saved = json.loads(reviews_path(tmp_path, "glp1-cancer").read_text(encoding="utf-8"))
    assert saved["claims"]["ck_a"]["verdict"] == "approve"


def test_import_parses_raw_correction_to_structured(tmp_path):
    export = tmp_path / "e.json"
    export.write_text(json.dumps({"claims": {"ck_a": {
        "verdict": "approve",
        "field_corrections": {"finding.value": {"raw": "2.50 ci 0.49-12.86 — per Table 3"}}}}}))
    import_reviews(tmp_path, export, slug="glp1-cancer")
    saved = json.loads(reviews_path(tmp_path, "glp1-cancer").read_text(encoding="utf-8"))
    corr = saved["claims"]["ck_a"]["field_corrections"]["finding.value"]
    assert corr == {"value": 2.5, "ci": [0.49, 12.86], "text": "2.50 ci 0.49-12.86", "note": "per Table 3"}
    assert "raw" not in corr


def test_import_stamps_was_for_text_correction(tmp_path):
    (tmp_path / "claims").mkdir()
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="GLP-1 RA"),
                     outcome=Facet(label="enrichment", code="C_enr"),
                     population=Facet(label="T2D"), content_key="ck_a"),
               tmp_path / "claims" / "c_1.json")
    export = tmp_path / "e.json"
    export.write_text(json.dumps({"claims": {"ck_a": {
        "verdict": "approve",
        "field_corrections": {"outcome.label": {"raw": "decreased — per Fig 2B"}}}}}))
    import_reviews(tmp_path, export, slug="glp1-cancer")
    saved = json.loads(reviews_path(tmp_path, "glp1-cancer").read_text(encoding="utf-8"))
    corr = saved["claims"]["ck_a"]["field_corrections"]["outcome.label"]
    assert corr["text"] == "decreased"
    assert corr["was"] == "enrichment"
