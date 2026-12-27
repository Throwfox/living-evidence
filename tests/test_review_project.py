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


def test_corrections_are_applied_to_the_findings_the_later_steps_read(tmp_path, capsys):
    """Two findings whose comparators were swapped: each keeps its own review key, so the
    corrections cannot be taken for each other's, and applying them twice changes nothing."""
    from living_evidence.tools.claims.hierarchy import attach_hierarchy, hierarchy_integrity
    from living_evidence.tools.schema.cli import main
    from living_evidence.tools.schema.models import EstimateAttributes, Study
    from tests.test_repeats import claim
    store = tmp_path / "demo"
    for name in ("claims", "studies"):
        (store / name).mkdir(parents=True)
    rows = []
    for cid, versus, value in (("c_a", "GLP-1 RA alone", 0.222), ("c_b", "SGLT2i alone", 0.193)):
        row = claim(cid, versus=versus, value=value, ci=(0.05, 0.6))
        row.estimate_attributes = EstimateAttributes(comparison_direction=f"Both vs {versus}", arm_ids=["both", versus])
        rows.append(attach_hierarchy(row))
        write_node(rows[-1], store / "claims" / f"{cid}.json")
    write_node(Study(study_id="s_1", venue_type="peer-reviewed-journal", title="T", claims=["c_a", "c_b"]),
               store / "studies" / "s_1.json")
    for row, versus in ((rows[0], "SGLT2i alone"), (rows[1], "GLP-1 RA alone")):
        assert main(["reviews", "record", row.review_keys["estimate"], "approve", "--kind", "estimate",
                     "--store", str(store), "--correct", f"comparator.label={versus}",
                     "--correct", f"estimate_attributes.comparison_direction=Both vs {versus}",
                     "--correct", f"estimate_attributes.arm_ids=both; {versus}"]) == 0
    capsys.readouterr()
    assert main(["reviews", "apply", "--store", str(store)]) == 0
    assert json.loads(capsys.readouterr().out)["claims_projected"] == 2
    a, b = (read_node(store / "claims" / f"{cid}.json") for cid in ("c_a", "c_b"))
    assert (a.comparator.label, a.finding.value) == ("SGLT2i alone", 0.222)
    assert (b.comparator.label, b.finding.value) == ("GLP-1 RA alone", 0.193)
    assert a.estimate_attributes.arm_ids == ["both", "SGLT2i alone"]
    assert a.review_keys == rows[0].review_keys and a.estimand_id != rows[0].estimand_id
    assert hierarchy_integrity(store)["failures"] == []
    main(["reviews", "apply", "--store", str(store)])
    assert json.loads(capsys.readouterr().out)["claims_projected"] == 0
    assert read_node(store / "claims" / "c_a.json") == a
    saved = json.loads((store / "reviews" / "demo.json").read_text())["claims"][rows[0].review_keys["estimate"]]
    assert saved["field_corrections"]["comparator.label"]["was"] == "GLP-1 RA alone"


def test_a_corrected_number_is_applied_once(tmp_path, capsys):
    from living_evidence.tools.claims.hierarchy import attach_hierarchy
    from living_evidence.tools.schema.cli import main
    from living_evidence.tools.schema.models import Study
    from tests.test_repeats import claim
    store = tmp_path / "demo"
    for name in ("claims", "studies"):
        (store / name).mkdir(parents=True)
    row = attach_hierarchy(claim("c_a", value=0.91, ci=(0.84, 0.99)))
    write_node(row, store / "claims" / "c_a.json")
    write_node(Study(study_id="s_1", venue_type="peer-reviewed-journal", title="T", claims=["c_a"]),
               store / "studies" / "s_1.json")
    assert main(["reviews", "record", row.review_keys["estimate"], "approve", "--kind", "estimate", "--store", str(store),
                 "--correct", "finding.value=0.87 CI 0.81-0.95",
                 "--correct", "finding.quote=Bronchus | 0.87 (0.81–0.95)"]) == 0
    capsys.readouterr()
    main(["reviews", "apply", "--store", str(store)])
    assert json.loads(capsys.readouterr().out)["claims_projected"] == 1
    finding = read_node(store / "claims" / "c_a.json").finding
    assert (finding.value, finding.ci, finding.quote) == (0.87, [0.81, 0.95], "Bronchus | 0.87 (0.81–0.95)")
    main(["reviews", "apply", "--store", str(store)])
    assert json.loads(capsys.readouterr().out)["claims_projected"] == 0
