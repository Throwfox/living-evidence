import json
import pytest
from pathlib import Path
from living_evidence.tools.review.reviews_io import record_verdict
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Claim, Facet, Study, VenueType


def _store(tmp_path):
    (tmp_path / "claims").mkdir()
    (tmp_path / "studies").mkdir()
    return tmp_path


def _claim(cid, ck):
    return Claim(claim_id=cid, study_id="s_1", frame="PICO",
                 intervention=Facet(label="GLP-1 RA"), outcome=Facet(label="out"),
                 population=Facet(label="pop"), content_key=ck, needs_review=True)


def test_records_one_claim_merge_safe(tmp_path):
    store = _store(tmp_path)
    write_node(_claim("c_1", "ck_1"), store / "claims" / "c_1.json")
    write_node(_claim("c_2", "ck_2"), store / "claims" / "c_2.json")
    (store / "reviews").mkdir()
    (store / "reviews" / "s.json").write_text(
        json.dumps({"claims": {"ck_2": {"verdict": "approve"}}}), encoding="utf-8")
    rollup = record_verdict(store, "s", "ck_1", "reject", note="bad")
    data = json.loads((store / "reviews" / "s.json").read_text(encoding="utf-8"))
    assert data["claims"]["ck_1"] == {"verdict": "reject", "note": "bad"}
    assert data["claims"]["ck_2"] == {"verdict": "approve"}      # sibling untouched
    assert rollup["rejected"] == 1 and rollup["approved"] == 1


def test_records_correction_parsed(tmp_path):
    store = _store(tmp_path)
    write_node(_claim("c_1", "ck_1"), store / "claims" / "c_1.json")
    record_verdict(store, "s", "ck_1", "flag",
                   corrections={"finding.value": "2.50 ci 0.49-12.86 — Table 3"})
    data = json.loads((store / "reviews" / "s.json").read_text(encoding="utf-8"))
    fc = data["claims"]["ck_1"]["field_corrections"]["finding.value"]
    assert fc == {"value": 2.50, "ci": [0.49, 12.86], "text": "2.50 ci 0.49-12.86", "note": "Table 3"}


def test_unknown_content_key_raises_no_write(tmp_path):
    store = _store(tmp_path)
    write_node(_claim("c_1", "ck_1"), store / "claims" / "c_1.json")
    with pytest.raises(ValueError):
        record_verdict(store, "s", "ck_missing", "approve")
    assert not (store / "reviews" / "s.json").exists()


def test_study_kind_writes_studies_section(tmp_path):
    store = _store(tmp_path)
    write_node(Study(study_id="s_1", title="T", identifiers={"pmid": "111"}, venue_type=VenueType.peer_reviewed_journal),
               store / "studies" / "s_1.json")
    # study content key is derived from identifiers; fetch it the same way the writer does
    from living_evidence.tools.review.identity import study_content_key
    ck = study_content_key({"pmid": "111"})
    record_verdict(store, "s", ck, "reject", kind="study", note="news")
    data = json.loads((store / "reviews" / "s.json").read_text(encoding="utf-8"))
    assert data["studies"][ck] == {"verdict": "reject", "note": "news"}


def test_invalid_verdict_raises(tmp_path):
    store = _store(tmp_path)
    write_node(_claim("c_1", "ck_1"), store / "claims" / "c_1.json")
    with pytest.raises(ValueError):
        record_verdict(store, "s", "ck_1", "maybe")


def test_record_verdict_stamps_was_for_text_target(tmp_path):
    store = _store(tmp_path)
    claim = Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                  intervention=Facet(label="GLP-1 RA"),
                  outcome=Facet(label="enrichment", code="C_enr"),
                  population=Facet(label="T2D"), content_key="ck_1")
    write_node(claim, store / "claims" / "c_1.json")
    record_verdict(store, "s", "ck_1", "flag",
                   corrections={"outcome.label": "decreased — per Fig 2B"})
    data = json.loads((store / "reviews" / "s.json").read_text(encoding="utf-8"))
    corr = data["claims"]["ck_1"]["field_corrections"]["outcome.label"]
    assert corr["text"] == "decreased"
    assert corr["was"] == "enrichment"


def test_record_verdict_no_was_for_numeric_target(tmp_path):
    store = _store(tmp_path)
    claim = Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                  intervention=Facet(label="GLP-1 RA"),
                  outcome=Facet(label="out"),
                  population=Facet(label="pop"), content_key="ck_1")
    write_node(claim, store / "claims" / "c_1.json")
    record_verdict(store, "s", "ck_1", "flag",
                   corrections={"finding.value": "2.50 ci 0.49-12.86 — Table 3"})
    data = json.loads((store / "reviews" / "s.json").read_text(encoding="utf-8"))
    corr = data["claims"]["ck_1"]["field_corrections"]["finding.value"]
    assert "was" not in corr


def test_malformed_claim_json_does_not_crash_record_verdict(tmp_path):
    """Error guard: a malformed c_bad.json alongside a valid claim must not raise."""
    store = _store(tmp_path)
    # valid claim
    valid = Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                  intervention=Facet(label="GLP-1 RA"),
                  outcome=Facet(label="enrichment", code="C_enr"),
                  population=Facet(label="T2D"), content_key="ck_1")
    write_node(valid, store / "claims" / "c_1.json")
    # malformed neighbour
    (store / "claims" / "c_bad.json").write_text("{ not json", encoding="utf-8")
    # should not raise; should still stamp `was` from the valid claim
    record_verdict(store, "s", "ck_1", "flag",
                   corrections={"outcome.label": "decreased — per Fig 2B"})
    data = json.loads((store / "reviews" / "s.json").read_text(encoding="utf-8"))
    corr = data["claims"]["ck_1"]["field_corrections"]["outcome.label"]
    assert corr["text"] == "decreased"
    assert corr["was"] == "enrichment"
