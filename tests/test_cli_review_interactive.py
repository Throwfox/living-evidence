import json
from pathlib import Path
from living_evidence.tools.schema.cli import main
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Claim, Facet, Study, VenueType, Verification


def _store(tmp_path):
    (tmp_path / "claims").mkdir()
    (tmp_path / "studies").mkdir()
    return tmp_path


def _claim(cid, ck, status=None):
    ec = Verification(status=status, note="n") if status else None
    return Claim(claim_id=cid, study_id="s_1", frame="PICO",
                 intervention=Facet(label="GLP-1 RA"), outcome=Facet(label="out"),
                 population=Facet(label="pop"), content_key=ck,
                 needs_review=True, review_reasons=["finding"], extraction_check=ec)


def _sub_claim(cid, ck):
    from living_evidence.tools.schema.models import RWEMethods
    return Claim(claim_id=cid, study_id="s_1", frame="PICO",
                 intervention=Facet(label="GLP-1 RA"),
                 outcome=Facet(label="cancer in BMI 30-40 kg/m²", is_primary=False),
                 population=Facet(label="pop"), content_key=ck,
                 needs_review=True, review_reasons=["finding"],
                 rwe=RWEMethods(subgroup_analyses=["BMI 30-40 kg/m²"]))


def test_review_queue_emits_json(tmp_path, capsys):
    store = _store(tmp_path)
    write_node(Study(study_id="s_1", title="T", identifiers={"pmid": "1"},
                     venue_type=VenueType.peer_reviewed_journal),
               store / "studies" / "s_1.json")
    write_node(_claim("c_1", "ck_1", status="mismatch"), store / "claims" / "c_1.json")
    rc = main(["review-queue", "--store", str(store)])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert out["counts"]["remaining"] == 1
    assert out["tiers"][0]["items"][0]["content_key"] == "ck_1"


def test_review_queue_outcomes_filter_drops_subgroup(tmp_path, capsys):
    store = _store(tmp_path)
    write_node(Study(study_id="s_1", title="T", identifiers={"pmid": "1"},
                     venue_type=VenueType.peer_reviewed_journal),
               store / "studies" / "s_1.json")
    write_node(_claim("c_1", "ck_1", status="mismatch"), store / "claims" / "c_1.json")
    write_node(_sub_claim("c_2", "ck_2"), store / "claims" / "c_2.json")
    rc = main(["review-queue", "--store", str(store), "--outcomes", "main"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert out["counts"]["flagged"] == 1  # subgroup claim excluded from the focus


def test_review_queue_bad_outcomes_token_errors(tmp_path, capsys):
    store = _store(tmp_path)
    write_node(_claim("c_1", "ck_1"), store / "claims" / "c_1.json")
    rc = main(["review-queue", "--store", str(store), "--outcomes", "bogus"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert "error" in out


def test_reviews_record_writes_and_rolls_up(tmp_path, capsys):
    store = _store(tmp_path)
    write_node(_claim("c_1", "ck_1"), store / "claims" / "c_1.json")
    rc = main(["reviews", "record", "--store", str(store), "ck_1", "reject",
               "--note", "bad", "--correct", "finding.value=2.50 ci 0.49-12.86 — Table 3"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert out["recorded"] == "ck_1"
    assert out["rollup"]["rejected"] == 1
    data = json.loads((store / "reviews" / f"{store.name}.json").read_text(encoding="utf-8"))
    fc = data["claims"]["ck_1"]["field_corrections"]["finding.value"]
    assert fc == {"value": 2.50, "ci": [0.49, 12.86], "text": "2.50 ci 0.49-12.86", "note": "Table 3"}


def test_reviews_record_bad_correct_syntax_errors(tmp_path, capsys):
    store = _store(tmp_path)
    write_node(_claim("c_1", "ck_1"), store / "claims" / "c_1.json")
    rc = main(["reviews", "record", "--store", str(store), "ck_1", "approve",
               "--correct", "no-equals-sign"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert "error" in out
    assert not (store / "reviews" / f"{store.name}.json").exists()


def test_reviews_record_unknown_key_errors(tmp_path, capsys):
    store = _store(tmp_path)
    write_node(_claim("c_1", "ck_1"), store / "claims" / "c_1.json")
    rc = main(["reviews", "record", "--store", str(store), "ck_missing", "approve"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert "error" in out


def test_record_then_overlay_applies(tmp_path, capsys):
    # round-trip: record reject -> overlay marks the claim rejected on read
    store = _store(tmp_path)
    write_node(_claim("c_1", "ck_1"), store / "claims" / "c_1.json")
    main(["reviews", "record", "--store", str(store), "ck_1", "reject"])
    capsys.readouterr()
    from living_evidence.tools.review.overlay import Overlay, apply_to_claim
    from living_evidence.tools.review.reviews_io import reviews_path
    ov = Overlay.load(reviews_path(store, store.name))
    claim = read_node(store / "claims" / "c_1.json")
    applied, verdict = apply_to_claim(claim, ov)
    assert verdict == "reject"
    assert applied.needs_review is False
