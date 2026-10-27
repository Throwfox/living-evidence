import json

from living_evidence.tools.normalize.governance import DIMENSIONS, vocabulary_identity
from living_evidence.tools.normalize.prepare_vocab_review import prepare_vocab_review_inputs
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Claim, ClaimRelevance, Facet, Finding


def test_prepare_review_inputs_freezes_active_records_and_dedupes_history(tmp_path):
    store = tmp_path / "store"
    (store / "claims").mkdir(parents=True)
    vocab = tmp_path / "vocab"
    vocab.mkdir()
    for dimension in DIMENSIONS:
        (vocab / f"{dimension}.json").write_text("[]", encoding="utf-8")
    claim = Claim(
        claim_id="c1", study_id="s1", frame="PICO", content_key="ck1",
        population=Facet(label="Adults", code="adult-proposed"),
        intervention=Facet(label="GLP-1 RA", code="glp1-proposed"),
        outcome=Facet(label="Cancer", code="cancer-proposed"),
        finding=Finding(value=1.0, quote="estimate"),
        relevance=ClaimRelevance(disposition="protocol_specific", reason="scope"),
        proposal_refs={"population": "p_active"},
    )
    write_node(claim, store / "claims" / "c_1.json")
    pool_dir = store / "_audit" / "proposal-pools"
    pool_dir.mkdir(parents=True)
    record = {
        "proposal_id": "p_active", "status": "review_pending",
        "dimension": "populations", "source_labels": ["Adults"],
        "entry": {"code": "adult-proposed", "label": "Adults",
                  "status": "provisional"},
    }
    (pool_dir / "source.json").write_text(json.dumps({
        "schema_version": 1, "pool_id": "source",
        "base_vocabulary": vocabulary_identity(vocab),
        "records": {"p_active": record, "p_unused": {**record,
                                                       "proposal_id": "p_unused"}},
    }), encoding="utf-8")
    row = {"dimension": "populations", "label": "Adults",
           "final_disposition": "found_no_overlap", "verified_ids": {}}
    for run in ("normalize-a", "normalize-b"):
        run_dir = store / "_audit" / "runs" / run
        run_dir.mkdir(parents=True)
        (run_dir / "bioportal-lookups.json").write_text(
            json.dumps([row]), encoding="utf-8")

    result = prepare_vocab_review_inputs(
        store, vocab, tmp_path / "review", timestamp="2026-10-26T12:00:00+00:00")
    assert result["active_proposal_ids"] == 1
    assert result["active_proposal_references"] == 1
    assert result["bioportal_history_files"] == 2
    assert result["bioportal_history_records"] == 1
    frozen = json.loads((tmp_path / "review" / "active-proposal-pool.json").read_text())
    assert set(frozen["records"]) == {"p_active"}
