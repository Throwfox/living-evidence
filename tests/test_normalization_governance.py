import json

import pytest

from living_evidence.agent.dual_normalizer import DualFieldNormalizer
from living_evidence.agent.bioportal_normalizer import BioPortalFirstNormalizer
from living_evidence.tools.normalize.crosswalk import FakeCrosswalkClient
from living_evidence.tools.normalize.governance import (
    DIMENSIONS, load_proposal_records, proposal_integrity, vocabulary_identity,
)
from living_evidence.tools.normalize.recover_lineage import recover_proposal_lineage
from living_evidence.tools.normalize.reconcile_existing_vocab import (
    reconcile_existing_vocabulary,
)
from living_evidence.tools.normalize.merge_duplicate_proposals import (
    merge_duplicate_proposals,
)
from living_evidence.tools.normalize.promote import apply_proposal_review
from living_evidence.tools.normalize.vocab import Vocab, VocabEntry, normalize_alias
from living_evidence.tools.pipeline.normalize_run import run_normalize
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Claim, ClaimRelevance, Facet, Finding


def _setup(tmp_path):
    store = tmp_path / "store"
    (store / "claims").mkdir(parents=True)
    root = tmp_path / "vocab"
    root.mkdir()
    values = {
        "populations": [("adult", "Adults")],
        "interventions": [("drug", "GLP-1 RA")],
        "comparators": [],
        "outcomes": [("known", "Known outcome")],
        "data_sources": [], "confounders": [],
    }
    for dim in DIMENSIONS:
        payload = [{"code": code, "label": label, "status": "validated"}
                   for code, label in values[dim]]
        (root / f"{dim}.json").write_text(json.dumps(payload), encoding="utf-8")
    return store, root


def _claim(cid, outcome):
    return Claim(
        claim_id=cid, study_id="s_1", frame="PICO", content_key=f"ck_{cid}",
        population=Facet(label="Adults"), intervention=Facet(label="GLP-1 RA"),
        outcome=Facet(label=outcome), finding=Finding(value=1.0, quote="estimate 1.0"),
        relevance=ClaimRelevance(disposition="protocol_specific", reason="in scope"),
    )


class CountingNormalizer:
    prompt_version = "counting-v1"

    def __init__(self, verdicts, identity="counting-fixed"):
        self.verdicts = verdicts
        self.cache_identity = identity
        self.calls = 0

    def normalize(self, label, dimension, vocab):
        self.calls += 1
        value = self.verdicts[label] if label in self.verdicts else {
            "code": None, "confidence": 0.0, "proposed_new": None}
        return json.loads(json.dumps(value))


def _proposal(code, label, synonyms=None):
    return {"code": None, "confidence": 0.5,
            "proposed_new": {"code": code, "label": label,
                             "synonyms": synonyms or []}}


def _pool(store, run_id):
    return json.loads((store / "_audit" / "runs" / run_id /
                       "proposal-pool.json").read_text(encoding="utf-8"))


def _delta(store, run_id):
    return json.loads((store / "_audit" / "runs" / run_id /
                       "proposed-vocabulary-delta.json").read_text(encoding="utf-8"))


def test_conservative_aliases_match_but_ambiguity_falls_through(tmp_path):
    path = tmp_path / "outcomes.json"
    vocab = Vocab("outcomes", path, {
        "a": VocabEntry(code="a", label="Progression–free   survival"),
    })
    assert normalize_alias("  PROGRESSION-free survival ") == normalize_alias(
        "Progression–free   survival")
    assert vocab.match("  PROGRESSION-free survival ").code == "a"
    vocab.entries["b"] = VocabEntry(code="b", label="Progression-free survival")
    assert vocab.match("progression-free survival") is None


def test_repeated_proposal_uses_one_pool_record_and_never_mutates_vocab(tmp_path):
    store, root = _setup(tmp_path)
    write_node(_claim("c_1", "Novel outcome"), store / "claims" / "c_1.json")
    write_node(_claim("c_2", "Novel outcome"), store / "claims" / "c_2.json")
    normalizer = CountingNormalizer({"Novel outcome": _proposal("novel", "Novel outcome")})
    before = {p.name: p.read_bytes() for p in root.glob("*.json")}
    result = run_normalize(store, normalizer, vocab_root=root)
    after = {p.name: p.read_bytes() for p in root.glob("*.json")}
    pool = _pool(store, result["run_id"])
    pending = [row for row in pool["records"].values()
               if row["status"] == "review_pending"]
    assert normalizer.calls == 1
    assert before == after
    assert len(pending) == 1 and pending[0]["occurrence_count"] == 2
    assert pending[0]["decision_identity"]["verdict_hash"]
    assert pending[0]["decision_identity"]["semantic_cache_key"]
    assert all(item["work_key"] for item in pending[0]["occurrences"])
    assert result["semantic_cache"]["run_hits"] == 0
    assert result["run_local_overlay_hits"] == 1
    assert result["run_local_overlay_avoided_calls"] == 1
    assert result["proposal_pool"]["occurrences_by_status"]["review_pending"] == 2
    assert result["proposal_pool"]["accounting_passed"] is True
    assert result["proposal_integrity"]["passed"] is True


def test_stable_existing_and_unmapped_decisions_reuse_across_completed_runs(tmp_path):
    store, root = _setup(tmp_path)
    write_node(_claim("c_1", "Existing wording"), store / "claims" / "c_1.json")
    first_n = CountingNormalizer({"Existing wording": {
        "code": "known", "confidence": 0.9, "proposed_new": None}})
    first = run_normalize(store, first_n, vocab_root=root)
    second_n = CountingNormalizer({"Existing wording": {
        "code": "known", "confidence": 0.9, "proposed_new": None}})
    second = run_normalize(store, second_n, vocab_root=root)
    assert first_n.calls == 1 and second_n.calls == 0
    assert second["semantic_cache"]["persistent_hits"] >= 1
    assert read_node(store / "claims" / "c_1.json").outcome.code == "known"


def test_explicit_unmapped_reuses_but_prompt_change_invalidates(tmp_path):
    store, root = _setup(tmp_path)
    write_node(_claim("c_1", "No concept"), store / "claims" / "c_1.json")
    verdicts = {"No concept": {
        "code": None, "confidence": 0.0, "proposed_new": None}}
    first_n = CountingNormalizer(verdicts)
    run_normalize(store, first_n, vocab_root=root)
    second_n = CountingNormalizer(verdicts)
    second = run_normalize(store, second_n, vocab_root=root)
    assert first_n.calls == 1 and second_n.calls == 0
    assert second["semantic_cache"]["persistent_hits"] >= 1
    third_n = CountingNormalizer(verdicts)
    third_n.prompt_version = "counting-v2"
    third = run_normalize(store, third_n, vocab_root=root)
    assert third_n.calls == 1
    assert third["semantic_cache"]["misses"] >= 1


def test_proposal_is_not_reused_across_completed_runs(tmp_path):
    store, root = _setup(tmp_path)
    write_node(_claim("c_1", "Novel"), store / "claims" / "c_1.json")
    verdict = {"Novel": _proposal("novel", "Novel")}
    first_n = CountingNormalizer(verdict)
    first = run_normalize(store, first_n, vocab_root=root)
    first_id = next(iter(_pool(store, first["run_id"])["records"]))
    second_n = CountingNormalizer(verdict)
    second = run_normalize(store, second_n, vocab_root=root)
    second_id = next(iter(_pool(store, second["run_id"])["records"]))
    assert first_n.calls == 1 and second_n.calls == 1
    assert first_id == second_id
    assert second["semantic_cache"]["persistent_hits"] == 0


def test_unmapped_rerun_clears_stale_proposal_code_and_reference(tmp_path):
    store, root = _setup(tmp_path)
    write_node(_claim("c_1", "Novel"), store / "claims" / "c_1.json")
    run_normalize(
        store, CountingNormalizer({"Novel": _proposal("novel", "Novel")}, "proposal"),
        vocab_root=root)
    assert read_node(store / "claims" / "c_1.json").outcome.code == "novel"
    result = run_normalize(
        store, CountingNormalizer({"Novel": {
            "code": None, "confidence": 0.0, "proposed_new": None}}, "unmapped"),
        vocab_root=root)
    claim = read_node(store / "claims" / "c_1.json")
    assert claim.outcome.code is None and claim.proposal_refs == {}
    assert result["synthesis_ready"] is False


def test_vocabulary_change_invalidates_persistent_cache(tmp_path):
    store, root = _setup(tmp_path)
    write_node(_claim("c_1", "Existing wording"), store / "claims" / "c_1.json")
    verdicts = {"Existing wording": {
        "code": "known", "confidence": 0.9, "proposed_new": None}}
    run_normalize(store, CountingNormalizer(verdicts), vocab_root=root)
    payload = json.loads((root / "outcomes.json").read_text(encoding="utf-8"))
    payload.append({"code": "other", "label": "Other", "status": "validated"})
    (root / "outcomes.json").write_text(json.dumps(payload), encoding="utf-8")
    second_n = CountingNormalizer(verdicts)
    second = run_normalize(store, second_n, vocab_root=root)
    assert second_n.calls == 1
    assert second["semantic_cache"]["persistent_hits"] == 0


def test_code_collision_is_quarantined_without_overwrite(tmp_path):
    store, root = _setup(tmp_path)
    write_node(_claim("c_1", "Wrong reuse"), store / "claims" / "c_1.json")
    before = (root / "outcomes.json").read_bytes()
    result = run_normalize(
        store, CountingNormalizer({"Wrong reuse": _proposal("known", "Different concept")}),
        vocab_root=root)
    pool = _pool(store, result["run_id"])
    assert (root / "outcomes.json").read_bytes() == before
    assert {row["status"] for row in pool["records"].values()} == {"quarantined"}
    assert result["by_dimension"]["outcomes"]["proposal_quarantined"] == 1
    assert result["completion_gate_passed"] is True
    completion = json.loads((store / "normalization-completion.json").read_text())
    assert completion["vocabulary_governance"]["required_for_current_synthesis"] is False
    assert completion["vocabulary_governance"]["pending_claims"] == 1


def test_conflicting_pool_proposals_keep_isolated_codes_and_block_synthesis(tmp_path):
    store, root = _setup(tmp_path)
    write_node(_claim("c_1", "Alpha"), store / "claims" / "c_1.json")
    write_node(_claim("c_2", "Beta"), store / "claims" / "c_2.json")
    result = run_normalize(store, CountingNormalizer({
        "Alpha": _proposal("shared", "Alpha concept"),
        "Beta": _proposal("shared", "Beta concept"),
    }), vocab_root=root)
    pool = _pool(store, result["run_id"])
    assert {row["status"] for row in pool["records"].values()} == {"quarantined"}
    first = read_node(store / "claims" / "c_1.json")
    second = read_node(store / "claims" / "c_2.json")
    assert first.outcome.code.startswith("shared--q-")
    assert second.outcome.code.startswith("shared--q-")
    assert first.outcome.code != second.outcome.code
    assert first.proposal_refs["outcome"]
    assert second.proposal_refs["outcome"]
    assert result["quarantined_claims_cleared"] == 2  # legacy metric name
    assert result["quarantined_claims_isolated"] == 2
    assert result["proposal_integrity"]["passed"] is True
    assert result["technical_complete"] is True
    assert result["completion_gate_reasons"] == []
    assert result["completion_gate_passed"] is True
    completion = json.loads((store / "normalization-completion.json").read_text())
    assert completion["vocabulary_governance"]["pending_claims"] == 2


def test_same_code_with_explicit_alias_reuses_one_run_local_proposal(tmp_path):
    store, root = _setup(tmp_path)
    write_node(_claim("c_1", "Overall survival"), store / "claims" / "c_1.json")
    write_node(_claim("c_2", "Overall survival (OS)"), store / "claims" / "c_2.json")
    result = run_normalize(store, CountingNormalizer({
        "Overall survival": _proposal(
            "overall-survival", "Overall survival", ["Overall survival (OS)"]),
        "Overall survival (OS)": _proposal(
            "overall-survival", "Overall survival (OS)", ["Overall survival"]),
    }), vocab_root=root)
    pool = _pool(store, result["run_id"])
    rows = list(pool["records"].values())
    assert len(rows) == 1
    assert rows[0]["status"] == "review_pending"
    assert rows[0]["occurrence_count"] == 2
    assert result["proposal_quarantined"] == 0


def test_run_local_provisional_synonym_overlay_avoids_second_model_call(tmp_path):
    store, root = _setup(tmp_path)
    write_node(_claim("c_1", "Overall survival"), store / "claims" / "c_1.json")
    write_node(
        _claim("c_2", "Overall survival (OS)"),
        store / "claims" / "c_2.json",
    )
    normalizer = CountingNormalizer({
        "Overall survival": _proposal(
            "overall-survival", "Overall survival", ["Overall survival (OS)"])
    })
    before = {path.name: path.read_bytes() for path in root.glob("*.json")}

    result = run_normalize(store, normalizer, vocab_root=root)

    after = {path.name: path.read_bytes() for path in root.glob("*.json")}
    first = read_node(store / "claims" / "c_1.json")
    second = read_node(store / "claims" / "c_2.json")
    pool = _pool(store, result["run_id"])
    row = next(iter(pool["records"].values()))
    assert normalizer.calls == 1
    assert result["run_local_overlay_hits"] == 1
    assert result["run_local_overlay_avoided_calls"] == 1
    assert result["run_local_overlay_ambiguous"] == 0
    assert result["run_local_overlay_proposal_ids"] == [
        first.proposal_refs["outcome"]]
    assert result["by_dimension"]["outcomes"]["run_local_provisional_match"] == 1
    assert first.outcome.code == second.outcome.code == "overall-survival"
    assert first.proposal_refs["outcome"] == second.proposal_refs["outcome"]
    assert row["occurrence_count"] == 2
    assert result["completion_gate_passed"] is True
    assert before == after


def test_ambiguous_run_local_alias_falls_through_to_normalizer(tmp_path):
    store, root = _setup(tmp_path)
    write_node(_claim("c_1", "Alpha result"), store / "claims" / "c_1.json")
    write_node(_claim("c_2", "Beta result"), store / "claims" / "c_2.json")
    write_node(_claim("c_3", "Shared result"), store / "claims" / "c_3.json")
    normalizer = CountingNormalizer({
        "Alpha result": _proposal("alpha", "Alpha result", ["Shared result"]),
        "Beta result": _proposal("beta", "Beta result", ["Shared result"]),
        "Shared result": {
            "code": None, "confidence": 0.0, "proposed_new": None,
        },
    })

    result = run_normalize(store, normalizer, vocab_root=root)

    third = read_node(store / "claims" / "c_3.json")
    assert normalizer.calls == 3
    assert result["run_local_overlay_hits"] == 0
    assert result["run_local_overlay_ambiguous"] == 1
    assert third.outcome.code is None
    assert "outcome" not in third.proposal_refs


def test_unknown_returned_code_is_recovered_as_review_gated_proposal(tmp_path):
    store, root = _setup(tmp_path)
    write_node(_claim("c_1", "Novel outcome"), store / "claims" / "c_1.json")
    result = run_normalize(store, CountingNormalizer({
        "Novel outcome": {
            "code": "novel-outcome", "confidence": 0.6, "proposed_new": None,
        },
    }), vocab_root=root)
    claim = read_node(store / "claims" / "c_1.json")
    assert claim.outcome.code == "novel-outcome"
    assert claim.proposal_refs["outcome"]
    assert result["invalid"] == 0


def test_unknown_returned_code_with_empty_proposal_object_is_recovered(tmp_path):
    store, root = _setup(tmp_path)
    write_node(_claim("c_1", "Novel outcome"), store / "claims" / "c_1.json")
    result = run_normalize(store, CountingNormalizer({
        "Novel outcome": {
            "code": "novel-outcome", "confidence": 0.6, "proposed_new": {},
        },
    }), vocab_root=root)
    claim = read_node(store / "claims" / "c_1.json")
    assert claim.outcome.code == "novel-outcome"
    assert claim.proposal_refs["outcome"]
    assert result["invalid"] == 0


def test_malformed_proposal_is_audited_in_pool_accounting(tmp_path):
    store, root = _setup(tmp_path)
    write_node(_claim("c_1", "Malformed"), store / "claims" / "c_1.json")
    result = run_normalize(store, CountingNormalizer({"Malformed": {
        "code": None, "confidence": 0.1,
        "proposed_new": {"code": "missing-label"}}}), vocab_root=root)
    pool = _pool(store, result["run_id"])
    assert len(pool["records"]) == 1
    assert next(iter(pool["records"].values()))["status"] == "quarantined"
    assert result["proposal_pool"]["occurrences"] == 1
    assert result["proposal_pool"]["accounting_passed"] is True


def test_interrupted_proposal_resume_is_idempotent(tmp_path, monkeypatch):
    store, root = _setup(tmp_path)
    write_node(_claim("c_1", "Novel"), store / "claims" / "c_1.json")
    import living_evidence.tools.pipeline.normalize_run as module
    real_write = module.write_node
    normalizer = CountingNormalizer({"Novel": _proposal("novel", "Novel")})
    monkeypatch.setattr(module, "write_node",
                        lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        run_normalize(store, normalizer, vocab_root=root)
    monkeypatch.setattr(module, "write_node", real_write)
    resumed_n = CountingNormalizer({"Novel": _proposal("novel", "Novel")})
    resumed = run_normalize(store, resumed_n, vocab_root=root)
    pool = _pool(store, resumed["run_id"])
    assert resumed_n.calls == 0
    assert len(pool["records"]) == 1
    assert next(iter(pool["records"].values()))["occurrence_count"] == 1
    assert resumed["proposal_integrity"]["passed"] is True


def test_interrupted_quarantine_resume_readmits_pool_without_backend(tmp_path, monkeypatch):
    store, root = _setup(tmp_path)
    write_node(_claim("c_1", "Alpha"), store / "claims" / "c_1.json")
    write_node(_claim("c_2", "Beta"), store / "claims" / "c_2.json")
    verdicts = {
        "Alpha": _proposal("shared", "Alpha concept"),
        "Beta": _proposal("shared", "Beta concept"),
    }
    import living_evidence.tools.pipeline.normalize_run as module
    real_write = module.write_node
    writes = 0

    def interrupt_after_collision(*args, **kwargs):
        nonlocal writes
        writes += 1
        if writes == 2:
            raise KeyboardInterrupt()
        return real_write(*args, **kwargs)

    monkeypatch.setattr(module, "write_node", interrupt_after_collision)
    with pytest.raises(KeyboardInterrupt):
        run_normalize(store, CountingNormalizer(verdicts), vocab_root=root)
    monkeypatch.setattr(module, "write_node", real_write)
    resumed_n = CountingNormalizer(verdicts)
    resumed = run_normalize(store, resumed_n, vocab_root=root)
    assert resumed_n.calls == 0
    assert resumed["proposal_integrity"]["passed"] is True


def test_traversal_order_does_not_change_proposal_identities(tmp_path):
    verdicts = {
        "Alpha": _proposal("alpha", "Alpha outcome"),
        "Beta": _proposal("beta", "Beta outcome"),
    }
    ids = []
    for name, order in (("a", ["Alpha", "Beta"]), ("b", ["Beta", "Alpha"])):
        store, root = _setup(tmp_path / name)
        for index, label in enumerate(order):
            write_node(_claim(f"c_{index}", label), store / "claims" / f"c_{index}.json")
        before = vocabulary_identity(root)["fingerprint"]
        result = run_normalize(store, CountingNormalizer(verdicts), vocab_root=root)
        ids.append(set(_pool(store, result["run_id"])["records"]))
        assert vocabulary_identity(root)["fingerprint"] == before
    assert ids[0] == ids[1]


def test_dual_final_cache_avoids_component_calls_on_second_run(tmp_path):
    store, root = _setup(tmp_path)
    write_node(_claim("c_1", "Existing wording"), store / "claims" / "c_1.json")
    verdict = {"Existing wording": {
        "code": "known", "confidence": 0.9, "proposed_new": None}}
    a1, b1 = CountingNormalizer(verdict, "a"), CountingNormalizer(verdict, "b")
    run_normalize(store, DualFieldNormalizer.from_normalizers(a1, b1), vocab_root=root)
    a2, b2 = CountingNormalizer(verdict, "a"), CountingNormalizer(verdict, "b")
    second = run_normalize(
        store, DualFieldNormalizer.from_normalizers(a2, b2), vocab_root=root)
    assert a1.calls == b1.calls == 1
    assert a2.calls == b2.calls == 0
    assert second["semantic_cache"]["persistent_hits"] >= 1


def test_dual_component_cache_survives_reconciliation_policy_change(tmp_path):
    store, root = _setup(tmp_path)
    write_node(_claim("c_1", "Existing wording"), store / "claims" / "c_1.json")
    verdict = {"Existing wording": {
        "code": "known", "confidence": 0.9, "proposed_new": None}}
    first = DualFieldNormalizer.from_normalizers(
        CountingNormalizer(verdict, "a"), CountingNormalizer(verdict, "b"))
    run_normalize(store, first, vocab_root=root)
    a2, b2 = CountingNormalizer(verdict, "a"), CountingNormalizer(verdict, "b")
    second_dual = DualFieldNormalizer.from_normalizers(a2, b2)
    second_dual.reconciliation_policy_version = "dual-reconciliation-v3"
    second = run_normalize(store, second_dual, vocab_root=root)
    # Final cache misses because policy changed; compatible A/B decisions hit.
    assert a2.calls == b2.calls == 0
    metrics = json.loads((store / "_audit" / "runs" / second["run_id"] /
                          "semantic-cache-metrics.json").read_text(encoding="utf-8"))
    assert any(row["cache_level"] == "final_reconciliation"
               and row["cache_disposition"] == "miss" for row in metrics)
    assert sum(row["cache_level"] == "component"
               and row["cache_disposition"] == "persistent_hit" for row in metrics) == 2


def test_unresolved_dual_disagreement_is_not_persisted_as_explicit_unmapped(tmp_path):
    store, root = _setup(tmp_path)
    write_node(_claim("c_1", "Disputed"), store / "claims" / "c_1.json")
    a_verdict = {"Disputed": {
        "code": "known", "confidence": 0.9, "proposed_new": None}}
    b_verdict = {"Disputed": {
        "code": None, "confidence": 0.0, "proposed_new": None}}
    a1, b1 = CountingNormalizer(a_verdict, "a"), CountingNormalizer(b_verdict, "b")
    run_normalize(store, DualFieldNormalizer.from_normalizers(a1, b1), vocab_root=root)
    a2, b2 = CountingNormalizer(a_verdict, "a"), CountingNormalizer(b_verdict, "b")
    second = run_normalize(
        store, DualFieldNormalizer.from_normalizers(a2, b2), vocab_root=root)
    # Component evidence is reusable, but final disagreement must be recomputed.
    assert a2.calls == b2.calls == 0
    metrics = json.loads((store / "_audit" / "runs" / second["run_id"] /
                          "semantic-cache-metrics.json").read_text(encoding="utf-8"))
    assert any(row["cache_level"] == "final_reconciliation"
               and row["cache_disposition"] == "miss" for row in metrics)


def test_reusing_bioportal_normalizer_does_not_leak_store_cache(tmp_path):
    store_a, root_a = _setup(tmp_path / "a")
    store_b, root_b = _setup(tmp_path / "b")
    write_node(_claim("c_1", "Existing wording"), store_a / "claims" / "c_1.json")
    write_node(_claim("c_1", "Existing wording"), store_b / "claims" / "c_1.json")
    fallback = CountingNormalizer({"Existing wording": {
        "code": "known", "confidence": 0.9, "proposed_new": None}})
    normalizer = BioPortalFirstNormalizer(FakeCrosswalkClient(), fallback)
    run_normalize(store_a, normalizer, vocab_root=root_a)
    run_normalize(store_b, normalizer, vocab_root=root_b)
    assert fallback.calls == 2


def test_delta_is_version_bound_and_activation_is_single_manifest_switch(tmp_path):
    store, root = _setup(tmp_path)
    write_node(_claim("c_1", "Novel"), store / "claims" / "c_1.json")
    result = run_normalize(
        store, CountingNormalizer({"Novel": _proposal("novel", "Novel")}),
        vocab_root=root)
    delta = _delta(store, result["run_id"])
    proposal_id = delta["proposals"][0]["proposal_id"]
    package = {"delta": delta, "decisions": {proposal_id: {"action": "publish"}}}
    preview = apply_proposal_review(package, vocab_root=root, apply=False)
    assert preview["published"] == 1
    assert not (root / ".vocab-manifest.json").exists()
    applied = apply_proposal_review(package, vocab_root=root, apply=True, now="T1")
    assert applied["applied"] is True
    assert Vocab.load("outcomes", root=root).entries["novel"].status == "validated"
    assert vocabulary_identity(root)["fingerprint"] == applied["fingerprint"]
    claim = read_node(store / "claims" / "c_1.json")
    assert claim.outcome.code == "novel" and claim.proposal_refs == {}
    assert proposal_integrity(store, root)["passed"] is True


def test_rejected_proposal_is_removed_from_claim_without_orphan(tmp_path):
    store, root = _setup(tmp_path)
    write_node(_claim("c_1", "Novel"), store / "claims" / "c_1.json")
    result = run_normalize(
        store, CountingNormalizer({"Novel": _proposal("novel", "Novel")}),
        vocab_root=root)
    delta = _delta(store, result["run_id"])
    proposal_id = delta["proposals"][0]["proposal_id"]
    applied = apply_proposal_review(
        {"delta": delta, "decisions": {
            proposal_id: {"action": "reject", "reason": "not atomic"}}},
        vocab_root=root, apply=True, now="TREJECT")
    claim = read_node(store / "claims" / "c_1.json")
    assert applied["rejected"] == 1 and applied["impacted_claims"] == 1
    assert claim.outcome.code is None and claim.proposal_refs == {}
    assert claim.needs_review is True
    assert proposal_integrity(store, root)["passed"] is True


def test_stale_delta_is_refused(tmp_path):
    store, root = _setup(tmp_path)
    write_node(_claim("c_1", "Novel"), store / "claims" / "c_1.json")
    result = run_normalize(
        store, CountingNormalizer({"Novel": _proposal("novel", "Novel")}),
        vocab_root=root)
    delta = _delta(store, result["run_id"])
    proposal_id = delta["proposals"][0]["proposal_id"]
    payload = json.loads((root / "outcomes.json").read_text(encoding="utf-8"))
    payload.append({"code": "changed", "label": "Changed", "status": "validated"})
    (root / "outcomes.json").write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="stale proposal delta"):
        apply_proposal_review(
            {"delta": delta, "decisions": {proposal_id: {"action": "publish"}}},
            vocab_root=root, apply=True)


def test_activation_failure_leaves_old_release_active(tmp_path):
    store, root = _setup(tmp_path)
    write_node(_claim("c_1", "Novel"), store / "claims" / "c_1.json")
    result = run_normalize(
        store, CountingNormalizer({"Novel": _proposal("novel", "Novel")}),
        vocab_root=root)
    delta = _delta(store, result["run_id"])
    proposal_id = delta["proposals"][0]["proposal_id"]
    before = vocabulary_identity(root)
    with pytest.raises(RuntimeError, match="activation stopped"):
        apply_proposal_review(
            {"delta": delta, "decisions": {proposal_id: {"action": "publish"}}},
            vocab_root=root, apply=True, now="TFAIL",
            activation_hook=lambda: (_ for _ in ()).throw(
                RuntimeError("activation stopped")))
    assert vocabulary_identity(root)["fingerprint"] == before["fingerprint"]
    assert not (root / ".vocab-manifest.json").exists()


def test_cache_metrics_record_prompt_size_latency_and_avoided_calls(tmp_path):
    store, root = _setup(tmp_path)
    for index in range(2):
        write_node(_claim(f"c_{index}", "Existing wording"),
                   store / "claims" / f"c_{index}.json")
    result = run_normalize(store, CountingNormalizer({"Existing wording": {
        "code": "known", "confidence": 0.9, "proposed_new": None}}), vocab_root=root)
    rows = json.loads((store / "_audit" / "runs" / result["run_id"] /
                       "semantic-cache-metrics.json").read_text(encoding="utf-8"))
    assert {row["cache_disposition"] for row in rows} >= {"miss", "run_hit"}
    assert all(row["prompt_characters_estimated"] > 0 for row in rows)
    assert all(row["prompt_tokens_estimated"] > 0 for row in rows)
    assert all(row["latency_ms"] >= 0 for row in rows)
    assert result["semantic_cache"]["avoided_calls"] >= 1


def _journal_record(proposal_id, code, label):
    entry = VocabEntry(code=code, label=label, status="provisional").model_dump()
    return {
        "proposal_id": proposal_id,
        "status": "review_pending",
        "dimension": "outcomes",
        "source_labels": [label],
        "normalized_source_labels": [normalize_alias(label)],
        "entry": entry,
        "entry_hash": "test-entry-hash",
        "decision_identity": {},
        "reason": None,
        "resolved_code": None,
        "conflicts": [],
        "created_at": "T0",
        "updated_at": "T0",
        "occurrences": [],
        "occurrence_count": 0,
    }


def test_integrity_replays_journal_only_proposal_pool(tmp_path):
    store, root = _setup(tmp_path)
    claim = _claim("c_1", "Journal outcome")
    claim.outcome.code = "journal-outcome"
    claim.proposal_refs = {"outcome": "p_journal"}
    write_node(claim, store / "claims" / "c_1.json")
    pool_dir = store / "_audit" / "proposal-pools"
    pool_dir.mkdir(parents=True)
    record = _journal_record("p_journal", "journal-outcome", "Journal outcome")
    update = {
        "schema_version": 1,
        "pool_id": "interrupted-run",
        "proposal_id": "p_journal",
        "record": record,
    }
    (pool_dir / "interrupted-run.jsonl").write_text(
        "{malformed\n" + json.dumps(update) + "\n",
        encoding="utf-8",
    )

    assert load_proposal_records(store)["p_journal"] == record
    result = proposal_integrity(store, root)
    assert result["passed"] is True
    assert result["checked_references"] == 1


def test_integrity_accepts_historical_original_code_for_quarantined_proposal(tmp_path):
    store, root = _setup(tmp_path)
    claim = _claim("c_1", "Historical quarantined outcome")
    claim.outcome.code = "historical-outcome"
    claim.proposal_refs = {"outcome": "p_quarantined"}
    write_node(claim, store / "claims" / "c_1.json")
    pool_dir = store / "_audit" / "proposal-pools"
    pool_dir.mkdir(parents=True)
    record = _journal_record(
        "p_quarantined", "historical-outcome", "Historical quarantined outcome")
    record["status"] = "quarantined"
    record["resolved_code"] = "historical-outcome--q-quarantine"
    update = {
        "schema_version": 1,
        "pool_id": "interrupted-run",
        "proposal_id": "p_quarantined",
        "record": record,
    }
    (pool_dir / "interrupted-run.jsonl").write_text(
        json.dumps(update) + "\n", encoding="utf-8")

    result = proposal_integrity(store, root)
    assert result["passed"] is True
    assert result["checked_references"] == 1


def test_lineage_recovery_materializes_journal_relinks_and_reconstruction(tmp_path):
    store, root = _setup(tmp_path)
    relink = _claim("c_relink", "Relinked outcome")
    relink.outcome.code = "relinked-outcome"
    relink.proposal_refs = {"outcome": "p_missing"}
    reconstruct = _claim("c_reconstruct", "Reconstructed outcome")
    reconstruct.outcome.code = "reconstructed-outcome"
    reconstruct.proposal_refs = {"outcome": "p_reconstructed"}
    write_node(relink, store / "claims" / "c_relink.json")
    write_node(reconstruct, store / "claims" / "c_reconstruct.json")
    pool_dir = store / "_audit" / "proposal-pools"
    pool_dir.mkdir(parents=True)
    record = _journal_record("p_original", "relinked-outcome", "Relinked outcome")
    update = {
        "schema_version": 1,
        "pool_id": "interrupted-run",
        "proposal_id": "p_original",
        "record": record,
    }
    (pool_dir / "interrupted-run.jsonl").write_text(
        json.dumps(update) + "\n", encoding="utf-8")
    source_run = "normalize-source-run"
    source_run_dir = store / "_audit" / "runs" / source_run
    source_run_dir.mkdir(parents=True)
    (source_run_dir / "field-ledger.json").write_text(json.dumps([
        {"disposition": "vocab_matched"},
        {"disposition": "proposal_integrity_failure"},
    ]), encoding="utf-8")
    (store / "normalization-completion.json").write_text(json.dumps({
        "run_id": source_run,
        "technical_completion": {"persistence_failures": 0},
    }), encoding="utf-8")

    preview = recover_proposal_lineage(
        store, root, allow_reconstruct=True, timestamp="2026-10-26T12:00:00+00:00")
    assert preview["applied"] is False
    assert preview["counts"] == {
        "materialized_records": 2,
        "claim_files_changed": 1,
        "references_relinked": 1,
        "records_reconstructed": 1,
        "unresolved": 0,
    }
    before_science = {
        path.name: _scientific_payload_for_test(json.loads(path.read_text(encoding="utf-8")))
        for path in sorted((store / "claims").glob("c_*.json"))
    }
    result = recover_proposal_lineage(
        store, root, apply=True, allow_reconstruct=True,
        timestamp="2026-10-26T12:00:00+00:00")

    after_science = {
        path.name: _scientific_payload_for_test(json.loads(path.read_text(encoding="utf-8")))
        for path in sorted((store / "claims").glob("c_*.json"))
    }
    assert before_science == after_science
    assert read_node(store / "claims" / "c_relink.json").proposal_refs["outcome"] == "p_original"
    assert read_node(store / "claims" / "c_reconstruct.json").proposal_refs["outcome"] == "p_reconstructed"
    recovered_pool = json.loads(
        (store / result["pool_path"]).read_text(encoding="utf-8"))
    assert set(recovered_pool["records"]) == {"p_original", "p_reconstructed"}
    reconstructed = recovered_pool["records"]["p_reconstructed"]
    assert reconstructed["status"] == "review_pending"
    assert reconstructed["recovery_provenance"]["original_model_decision_available"] is False
    assert result["proposal_integrity_after"]["passed"] is True
    refresh = result["completion_gate_refresh"]
    assert refresh["status"] == "refreshed"
    assert refresh["field_records"] == 1
    assert refresh["excluded_resolved_integrity_failures"] == 1
    assert refresh["pending_active_proposal_ids"] == 2


def _scientific_payload_for_test(value):
    value = dict(value)
    value.pop("proposal_refs", None)
    return value


def test_existing_vocabulary_reconciliation_applies_only_unique_nonquarantined_match(
        tmp_path):
    store, root = _setup(tmp_path)
    outcomes = json.loads((root / "outcomes.json").read_text(encoding="utf-8"))
    outcomes[0]["synonyms"] = ["Current vocabulary alias"]
    (root / "outcomes.json").write_text(json.dumps(outcomes), encoding="utf-8")

    matched = _claim("c_matched", "Current vocabulary alias")
    matched.outcome.code = "provisional-alias"
    matched.proposal_refs = {"outcome": "p_matched"}
    matched.review_reasons = ["normalize: outcome proposal requires semantic review"]
    matched.needs_review = True
    quarantined = _claim("c_quarantined", "Current vocabulary alias")
    quarantined.outcome.code = "quarantined-alias"
    quarantined.proposal_refs = {"outcome": "p_quarantined"}
    quarantined.review_reasons = ["normalize: outcome proposal requires semantic review"]
    quarantined.needs_review = True
    write_node(matched, store / "claims" / "c_matched.json")
    write_node(quarantined, store / "claims" / "c_quarantined.json")

    matched_record = _journal_record(
        "p_matched", "provisional-alias", "Current vocabulary alias")
    quarantined_record = _journal_record(
        "p_quarantined", "quarantined-alias", "Current vocabulary alias")
    quarantined_record["status"] = "quarantined"
    quarantined_record["resolved_code"] = "quarantined-alias--q-quarantine"
    pool_dir = store / "_audit" / "proposal-pools"
    pool_dir.mkdir(parents=True)
    pool_id = "normalize-source-run"
    (pool_dir / f"{pool_id}.json").write_text(json.dumps({
        "schema_version": 1,
        "pool_id": pool_id,
        "base_vocabulary": vocabulary_identity(root),
        "records": {
            "p_matched": matched_record,
            "p_quarantined": quarantined_record,
        },
    }), encoding="utf-8")
    run_dir = store / "_audit" / "runs" / pool_id
    run_dir.mkdir(parents=True)
    (run_dir / "field-ledger.json").write_text(
        json.dumps([{"disposition": "vocab_matched"}]), encoding="utf-8")
    (store / "normalization-completion.json").write_text(json.dumps({
        "run_id": pool_id,
        "technical_completion": {"persistence_failures": 0},
        "lineage_recovery": {
            "source_field_ledger": f"_audit/runs/{pool_id}/field-ledger.json",
        },
    }), encoding="utf-8")

    before = (store / "claims" / "c_matched.json").read_bytes()
    preview = reconcile_existing_vocabulary(
        store, root, timestamp="2026-10-26T12:00:00+00:00")
    assert preview["counts"]["safe_proposals_resolved"] == 1
    assert preview["counts"]["proposal_categories"] == {
        "quarantined": 1, "safe_match": 1}
    assert (store / "claims" / "c_matched.json").read_bytes() == before

    result = reconcile_existing_vocabulary(
        store, root, apply=True, timestamp="2026-10-26T12:00:00+00:00")
    updated = read_node(store / "claims" / "c_matched.json")
    retained = read_node(store / "claims" / "c_quarantined.json")
    assert updated.outcome.code == "known"
    assert updated.proposal_refs == {}
    assert updated.needs_review is False
    assert retained.proposal_refs == {"outcome": "p_quarantined"}
    assert result["proposal_integrity_after"]["passed"] is True
    assert result["completion_gate_refresh"]["pending_active_proposal_ids"] == 1


def test_duplicate_proposal_merge_relinks_exact_same_dimension_records(tmp_path):
    store, root = _setup(tmp_path)
    first = _claim("c_first", "Cancer incidence")
    first.outcome.code = "cancer-incidence-a"
    first.proposal_refs = {"outcome": "p_first"}
    first.needs_review = True
    first.review_reasons = ["normalize: outcome proposal requires semantic review"]
    second = _claim("c_second", "Cancer-incidence")
    second.outcome.code = "cancer-incidence-b"
    second.proposal_refs = {"outcome": "p_second"}
    second.needs_review = True
    second.review_reasons = ["normalize: outcome proposal requires semantic review"]
    write_node(first, store / "claims" / "c_first.json")
    write_node(second, store / "claims" / "c_second.json")

    first_record = _journal_record("p_first", "cancer-incidence-a", "Cancer incidence")
    first_record["occurrence_count"] = 2
    second_record = _journal_record("p_second", "cancer-incidence-b", "Cancer-incidence")
    pool_dir = store / "_audit" / "proposal-pools"
    pool_dir.mkdir(parents=True)
    pool_id = "normalize-source-run"
    (pool_dir / f"{pool_id}.json").write_text(json.dumps({
        "schema_version": 1, "pool_id": pool_id,
        "base_vocabulary": vocabulary_identity(root),
        "records": {"p_first": first_record, "p_second": second_record},
    }), encoding="utf-8")
    run_dir = store / "_audit" / "runs" / pool_id
    run_dir.mkdir(parents=True)
    (run_dir / "field-ledger.json").write_text(
        json.dumps([{"disposition": "proposed"}]), encoding="utf-8")
    (store / "normalization-completion.json").write_text(json.dumps({
        "run_id": pool_id,
        "technical_completion": {"persistence_failures": 0},
        "lineage_recovery": {
            "source_field_ledger": f"_audit/runs/{pool_id}/field-ledger.json",
        },
    }), encoding="utf-8")

    preview = merge_duplicate_proposals(
        store, root, timestamp="2026-10-26T12:00:00+00:00")
    assert preview["counts"]["eligible_duplicate_groups"] == 1
    assert preview["counts"]["duplicate_proposal_ids_merged"] == 1
    assert read_node(store / "claims" / "c_second.json").proposal_refs == {
        "outcome": "p_second"}

    result = merge_duplicate_proposals(
        store, root, apply=True, timestamp="2026-10-26T12:00:00+00:00")
    updated = read_node(store / "claims" / "c_second.json")
    assert updated.proposal_refs == {"outcome": "p_first"}
    assert updated.outcome.code == "cancer-incidence-a"
    assert result["proposal_integrity_after"]["passed"] is True
    assert result["completion_gate_refresh"]["pending_active_proposal_ids"] == 1
    merge_pool = json.loads((store / result["pool_path"]).read_text(encoding="utf-8"))
    assert merge_pool["records"]["p_first"]["merged_proposal_ids"] == ["p_second"]


def test_duplicate_proposal_merge_retains_quarantine_and_cross_dimension(tmp_path):
    store, root = _setup(tmp_path)
    outcome = _claim("c_outcome", "Shared label")
    outcome.outcome.code = "outcome-code"
    outcome.proposal_refs = {"outcome": "p_outcome"}
    intervention = _claim("c_intervention", "Known outcome")
    intervention.intervention = Facet(label="Shared label", code="intervention-code")
    intervention.proposal_refs = {"intervention": "p_intervention"}
    quarantined = _claim("c_quarantine", "Shared label")
    quarantined.outcome.code = "quarantine-code"
    quarantined.proposal_refs = {"outcome": "p_quarantine"}
    for claim in (outcome, intervention, quarantined):
        write_node(claim, store / "claims" / f"{claim.claim_id}.json")

    records = {
        "p_outcome": _journal_record("p_outcome", "outcome-code", "Shared label"),
        "p_intervention": {
            **_journal_record("p_intervention", "intervention-code", "Shared label"),
            "dimension": "interventions",
        },
        "p_quarantine": {
            **_journal_record("p_quarantine", "quarantine-code", "Shared label"),
            "status": "quarantined", "resolved_code": "quarantine-code",
        },
    }
    pool_dir = store / "_audit" / "proposal-pools"
    pool_dir.mkdir(parents=True)
    (pool_dir / "source.json").write_text(json.dumps({
        "schema_version": 1, "pool_id": "source",
        "base_vocabulary": vocabulary_identity(root), "records": records,
    }), encoding="utf-8")
    run_dir = store / "_audit" / "runs" / "source"
    run_dir.mkdir(parents=True)
    (run_dir / "field-ledger.json").write_text("[]", encoding="utf-8")
    (store / "normalization-completion.json").write_text(json.dumps({
        "technical_completion": {"persistence_failures": 0},
        "lineage_recovery": {"source_field_ledger":
                             "_audit/runs/source/field-ledger.json"},
    }), encoding="utf-8")

    result = merge_duplicate_proposals(store, root)
    assert result["counts"]["eligible_duplicate_groups"] == 0
    assert result["counts"]["duplicate_proposal_ids_merged"] == 0
