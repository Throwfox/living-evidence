import json
from living_evidence.tools.schema.cli import main
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Study, Claim, Facet, Finding, VenueType


def _seed(store):
    (store / "studies").mkdir(parents=True); (store / "claims").mkdir(); (store / "fulltext").mkdir()
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                     identifiers={"pmid": "42164611"}, title="t", study_type="primary"),
               store / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="Liraglutide"), outcome=Facet(label="EC"),
                     population=Facet(label="adults"), content_key="ck_xyz",
                     finding=Finding(effect="RR", value=1.0)),
               store / "claims" / "c_1.json")


def test_review_ui_generates_html(tmp_path):
    store = tmp_path / "store"; _seed(store)
    main(["init", str(store)])
    rc = main(["review-ui", "--store", str(store)])
    assert rc == 0
    assert (store / "review-store.html").exists()


def test_reviews_import_merges_and_records_phase(tmp_path):
    store = tmp_path / "store"; _seed(store)
    main(["init", str(store)])
    exp = tmp_path / "exp.json"
    exp.write_text(json.dumps({"claims": {"ck_xyz": {"verdict": "approve"}}}))
    rc = main(["reviews", "import", str(exp), "--store", str(store)])
    assert rc == 0
    saved = json.loads((store / "reviews" / "store.json").read_text(encoding="utf-8"))
    assert saved["claims"]["ck_xyz"]["verdict"] == "approve"
    state = json.loads((store / "state.json").read_text(encoding="utf-8"))
    assert state["phases"]["review"]["status"] == "done"
    assert state["phases"]["review"]["counts"]["approved"] == 1


def test_read_applies_review_overlay(tmp_path, capsys):
    from living_evidence.tools.schema.cli import main
    from living_evidence.tools.schema.mdio import write_node
    from living_evidence.tools.schema.models import Claim, Facet, Finding
    import json
    store = tmp_path / "store"; (store / "claims").mkdir(parents=True); (store / "reviews").mkdir()
    cpath = store / "claims" / "c_1.json"
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="Tirzepatide"), outcome=Facet(label="thyroid ca"),
                     population=Facet(label="adults"), content_key="ck_xyz",
                     finding=Finding(effect="OR", value=1.22, ci=[0.22, 6.8])), cpath)
    (store / "reviews" / "store.json").write_text(json.dumps({"claims": {"ck_xyz": {
        "verdict": "flag",
        "field_corrections": {"finding.value": {"value": 2.5, "ci": [0.49, 12.86], "note": "per Table 3"}}}}}))
    rc = main(["read", str(cpath)])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["finding"]["value"] == 2.5 and out["finding"]["ci"] == [0.49, 12.86]
    assert out["needs_review"] is True
