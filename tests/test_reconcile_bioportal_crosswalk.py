import json

from living_evidence.tools.normalize.governance import DIMENSIONS, vocabulary_identity
from living_evidence.tools.normalize.reconcile_bioportal_crosswalk import (
    reconcile_bioportal_crosswalk,
)
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Claim, ClaimRelevance, Facet, Finding


def _setup(tmp_path):
    store = tmp_path / "store"
    (store / "claims").mkdir(parents=True)
    vocab = tmp_path / "vocab"
    vocab.mkdir()
    for dimension in DIMENSIONS:
        payload = []
        if dimension == "outcomes":
            payload = [{"code": "local-cancer", "label": "Cancer outcome",
                        "status": "validated",
                        "crosswalk": {"SNOMEDCT": "363406005"}}]
        (vocab / f"{dimension}.json").write_text(json.dumps(payload), encoding="utf-8")
    return store, vocab


def test_bioportal_crosswalk_resolves_one_existing_local_code(tmp_path):
    store, vocab = _setup(tmp_path)
    claim = Claim(
        claim_id="c_1", study_id="s_1", frame="PICO", content_key="ck_1",
        population=Facet(label="Adults"), intervention=Facet(label="GLP-1 RA"),
        outcome=Facet(label="Colorectal malignancy", code="provisional-cancer"),
        finding=Finding(value=1.0, quote="estimate"),
        relevance=ClaimRelevance(disposition="protocol_specific", reason="scope"),
        proposal_refs={"outcome": "p_cancer"},
        review_reasons=["normalize: outcome proposal requires semantic review"],
        needs_review=True,
    )
    write_node(claim, store / "claims" / "c_1.json")
    pool_dir = store / "_audit" / "proposal-pools"
    pool_dir.mkdir(parents=True)
    record = {
        "proposal_id": "p_cancer", "status": "review_pending",
        "dimension": "outcomes", "source_labels": ["Colorectal malignancy"],
        "entry": {"code": "provisional-cancer", "label": "Colorectal malignancy",
                  "status": "provisional"},
    }
    (pool_dir / "source.json").write_text(json.dumps({
        "schema_version": 1, "pool_id": "source",
        "base_vocabulary": vocabulary_identity(vocab),
        "records": {"p_cancer": record},
    }), encoding="utf-8")
    run_dir = store / "_audit" / "runs" / "source"
    run_dir.mkdir(parents=True)
    (run_dir / "field-ledger.json").write_text("[]", encoding="utf-8")
    (store / "normalization-completion.json").write_text(json.dumps({
        "technical_completion": {"persistence_failures": 0},
        "lineage_recovery": {"source_field_ledger":
                             "_audit/runs/source/field-ledger.json"},
    }), encoding="utf-8")
    evidence = tmp_path / "evidence.json"
    evidence.write_text(json.dumps({"records": {"p_cancer": {
        "review_tier": "bioportal_canonical_quick_review",
        "canonical_matches": [{"ontology": "SNOMEDCT", "code": "363406005",
                               "obsolete": False}],
    }}}), encoding="utf-8")

    preview = reconcile_bioportal_crosswalk(store, vocab, evidence)
    assert preview["counts"]["safe_proposals_resolved"] == 1
    assert read_node(store / "claims" / "c_1.json").outcome.code == "provisional-cancer"
    result = reconcile_bioportal_crosswalk(store, vocab, evidence, apply=True)
    updated = read_node(store / "claims" / "c_1.json")
    assert updated.outcome.code == "local-cancer"
    assert updated.proposal_refs == {}
    assert result["proposal_integrity_after"]["passed"] is True


def test_bioportal_crosswalk_keeps_expert_and_quarantined_records(tmp_path):
    store, vocab = _setup(tmp_path)
    for suffix, status, tier in (
        ("expert", "review_pending", "bioportal_related_expert_review"),
        ("quarantine", "quarantined", "bioportal_canonical_quick_review"),
    ):
        claim = Claim(
            claim_id=f"c_{suffix}", study_id="s_1", frame="PICO",
            content_key=f"ck_{suffix}", population=Facet(label="Adults"),
            intervention=Facet(label="GLP-1 RA"),
            outcome=Facet(label="Colorectal malignancy", code=f"code-{suffix}"),
            finding=Finding(value=1.0, quote="estimate"),
            relevance=ClaimRelevance(disposition="protocol_specific", reason="scope"),
            proposal_refs={"outcome": f"p_{suffix}"},
        )
        write_node(claim, store / "claims" / f"c_{suffix}.json")
    records = {suffix: {
        "proposal_id": suffix, "status": status, "dimension": "outcomes",
        "source_labels": ["Colorectal malignancy"],
        "entry": {"code": f"code-{suffix.removeprefix('p_')}",
                  "label": "Colorectal malignancy", "status": "provisional"},
        **({"resolved_code": "code-quarantine"} if status == "quarantined" else {}),
    } for suffix, status in (("p_expert", "review_pending"),
                             ("p_quarantine", "quarantined"))}
    pool_dir = store / "_audit" / "proposal-pools"
    pool_dir.mkdir(parents=True)
    (pool_dir / "source.json").write_text(json.dumps({
        "schema_version": 1, "pool_id": "source",
        "base_vocabulary": vocabulary_identity(vocab), "records": records,
    }), encoding="utf-8")
    evidence = tmp_path / "evidence.json"
    evidence.write_text(json.dumps({"records": {
        "p_expert": {"review_tier": "bioportal_related_expert_review",
                     "canonical_matches": [{"ontology": "SNOMEDCT",
                                            "code": "363406005"}]},
        "p_quarantine": {"review_tier": "bioportal_canonical_quick_review",
                         "canonical_matches": [{"ontology": "SNOMEDCT",
                                                "code": "363406005"}]},
    }}), encoding="utf-8")
    result = reconcile_bioportal_crosswalk(store, vocab, evidence)
    assert result["counts"]["safe_proposals_resolved"] == 0
    assert result["counts"]["proposal_categories"] == {
        "expert_review": 1, "quarantined": 1}
