import json

import pytest

from living_evidence.tools.canonical.rollup import build_canonical_questions
from living_evidence.tools.dashboard.build import build_dashboard
from living_evidence.tools.normalize.normalizer import FakeNormalizer, NormalizerUnreachable
from living_evidence.tools.normalize.resilience import (
    CircuitBreaker, NormalizationGateError, append_work_ledger_entry,
    load_completion, load_work_ledger, save_work_ledger,
)
from living_evidence.tools.pipeline.normalize_run import run_normalize
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import (
    Claim, ClaimContentAssessment, ClaimRelevance, EvidenceSpan, Facet, Finding, RWEMethods,
    Study, Verification, VenueType,
)
from living_evidence.tools.state.ledger import new_state, record_normalize


def _setup(tmp_path):
    (tmp_path / "claims").mkdir()
    root = tmp_path / "vocab"
    root.mkdir()
    values = {
        "populations": [("pop", "Adults")],
        "interventions": [("drug", "GLP-1 RA")],
        "comparators": [("control", "Usual care")],
        "outcomes": [("out", "Cancer incidence")],
        "data_sources": [], "confounders": [],
    }
    for dim, entries in values.items():
        payload = [{"code": code, "label": label, "status": "validated"}
                   for code, label in entries]
        (root / f"{dim}.json").write_text(json.dumps(payload), encoding="utf-8")
    return tmp_path, root


def _claim(cid="c_1", *, outcome="Cancer incidence", comparator=None, rwe=None):
    return Claim(
        claim_id=cid, study_id="s_1", frame="PICO", content_key=f"ck_{cid}",
        population=Facet(label="Adults"), intervention=Facet(label="GLP-1 RA"),
        comparator=Facet(label=comparator) if comparator else None,
        outcome=Facet(label=outcome),
        finding=Finding(effect="HR", value=1.0, quote="estimate 1.0"),
        evidence=[EvidenceSpan(
            field="finding", quote="estimate 1.0", chunk_id="ch_1",
            document_sha256="doc", start_char=0, end_char=12, valid=True)],
        relevance=ClaimRelevance(disposition="protocol_specific", reason="in scope"),
        rwe=rwe,
    )


class FlakyNormalizer:
    def __init__(self):
        self.calls = 0

    def normalize(self, label, dimension, vocab):
        self.calls += 1
        if self.calls == 1:
            raise NormalizerUnreachable("temporary timeout", failure_type="timeout")
        return {"code": "out", "confidence": 1.0, "proposed_new": None}


class AuthFailureNormalizer:
    def __init__(self):
        self.calls = 0

    def normalize(self, label, dimension, vocab):
        self.calls += 1
        raise NormalizerUnreachable("401 unauthorized: invalid API key")


def test_transient_failure_is_retried_and_gate_passes(tmp_path):
    store, root = _setup(tmp_path)
    claim = _claim(outcome="New wording")
    write_node(claim, store / "claims" / "c_1.json")
    normalizer = FlakyNormalizer()
    result = run_normalize(store, normalizer, vocab_root=root)
    assert normalizer.calls == 2
    assert result["retry_failures"] == 1
    assert result["completion_gate_passed"] is True
    assert read_node(store / "claims" / "c_1.json").outcome.code == "out"


def test_circuit_breaker_stops_failure_cascade(tmp_path):
    store, root = _setup(tmp_path)
    for i in range(3):
        write_node(_claim(f"c_{i}", outcome=f"unknown {i}"),
                   store / "claims" / f"c_{i}.json")
    result = run_normalize(
        store, FakeNormalizer(raise_on={f"unknown {i}" for i in range(3)}),
        vocab_root=root,
        run_config={"resilience": {"max_attempts": 1, "failure_threshold": 1}},
    )
    assert result["normalizer_unreachable"] == 3
    assert result["circuit_open"] == 2
    assert result["completion_gate_passed"] is False
    ledger = load_work_ledger(store)
    assert ledger["active_run_id"] == result["run_id"]


def test_technically_incomplete_completed_run_resumes_successful_fields(tmp_path):
    store, root = _setup(tmp_path)
    write_node(_claim("c_1", outcome="temporarily unavailable"),
               store / "claims" / "c_1.json")
    normalizer = FakeNormalizer(
        by_label={"temporarily unavailable": {
            "code": "out", "confidence": 1.0, "proposed_new": None}},
        raise_on={"temporarily unavailable"})
    first = run_normalize(
        store, normalizer, vocab_root=root,
        run_config={"resilience": {"max_attempts": 1, "failure_threshold": 5}},
    )
    assert first["technical_complete"] is False
    normalizer._raise_on.clear()
    repaired = run_normalize(
        store, normalizer, vocab_root=root,
        run_config={"resilience": {"max_attempts": 1, "failure_threshold": 5}},
    )
    assert repaired["resumed_fields"] == 2
    assert repaired["technical_complete"] is True
    assert load_work_ledger(store)["active_run_id"] is None


def test_permanent_auth_failure_does_not_retry_and_opens_immediately(tmp_path):
    store, root = _setup(tmp_path)
    for i in range(2):
        write_node(_claim(f"c_{i}", outcome=f"unknown {i}"),
                   store / "claims" / f"c_{i}.json")
    normalizer = AuthFailureNormalizer()
    result = run_normalize(store, normalizer, vocab_root=root)
    assert normalizer.calls == 1
    assert result["circuit_open"] == 1
    circuit = json.loads((store / "_audit" / "runs" / result["run_id"] /
                          "circuit-breakers.json").read_text(encoding="utf-8"))
    assert circuit[0]["state"] == "open"
    assert circuit[0]["transitions"][0]["reason"] == "non_retryable"


def test_breaker_half_open_probe_closes_after_success():
    now = [0.0]
    breaker = CircuitBreaker("backend:model:role", failure_threshold=1,
                             cooldown_seconds=5, clock=lambda: now[0])
    breaker.failure()
    with pytest.raises(NormalizerUnreachable):
        breaker.before_call()
    now[0] = 6.0
    breaker.before_call()
    assert breaker.state == "half_open"
    breaker.success()
    assert breaker.state == "closed"


def test_explicit_unmapped_is_technically_complete_but_not_synthesis_ready(tmp_path):
    store, root = _setup(tmp_path)
    write_node(_claim(outcome="No matching concept"), store / "claims" / "c_1.json")
    result = run_normalize(store, FakeNormalizer(), vocab_root=root)
    assert result["technical_complete"] is True
    assert result["synthesis_ready"] is False
    assert result["completion_gate_passed"] is False
    state = new_state(str(store), now="2026-09-30T00:00:00Z")
    record_normalize(state, result, now="2026-09-30T00:00:00Z")
    assert state.phases["normalize"].status.value == "blocked"


def test_present_uncoded_comparator_blocks_readiness(tmp_path):
    store, root = _setup(tmp_path)
    write_node(_claim(comparator="Different comparator"), store / "claims" / "c_1.json")
    result = run_normalize(store, FakeNormalizer(), vocab_root=root)
    assert result["technical_complete"] is True
    assert result["synthesis_ready"] is False
    failure = load_completion(store)["synthesis_readiness"]["failures"][0]
    assert failure["required_fields_not_coded"] == ["comparator"]


def test_missing_exact_finding_evidence_blocks_readiness(tmp_path):
    store, root = _setup(tmp_path)
    write_node(_claim().model_copy(update={"evidence": []}),
               store / "claims" / "c_1.json")

    result = run_normalize(store, FakeNormalizer(), vocab_root=root)

    assert result["technical_complete"] is True
    assert result["synthesis_ready"] is False
    failure = load_completion(store)["synthesis_readiness"]["failures"][0]
    assert failure["required_evidence_missing"] == ["finding"]
    assert failure["invalid_evidence_fields"] == []


def test_partial_extraction_claims_are_normalized_but_block_formal_synthesis(tmp_path):
    store, root = _setup(tmp_path)
    (store / "studies").mkdir()
    write_node(_claim(), store / "claims" / "c_1.json")
    write_node(Study(
        study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
        identifiers={}, title="Partially covered paper", study_type="primary",
        claims=["c_1"], extraction_coverage={
            "coverage_status": "partial", "successful_chunks": 2,
            "total_chunks": 3,
            "failed_chunks": [{"chunk_id": "ch_3", "error": "timeout"}],
        }), store / "studies" / "s_1.json")

    result = run_normalize(store, FakeNormalizer(), vocab_root=root)

    assert result["technical_complete"] is True
    assert result["synthesis_ready"] is False
    assert result["completion_gate_passed"] is False
    normalized = read_node(store / "claims" / "c_1.json")
    assert normalized.population.code == "pop"
    failure = load_completion(store)["synthesis_readiness"]["failures"][0]
    assert failure["required_fields_not_coded"] == []
    assert failure["extraction_coverage"]["status"] == "partial"
    assert failure["extraction_coverage"]["successful_chunks"] == 2


def test_tier2_failure_does_not_change_core_readiness(tmp_path):
    store, root = _setup(tmp_path)
    rwe = RWEMethods(data_source_name="unreachable source")
    write_node(_claim(rwe=rwe), store / "claims" / "c_1.json")
    result = run_normalize(
        store, FakeNormalizer(raise_on={"unreachable source"}), vocab_root=root)
    assert result["technical_complete"] is False
    assert result["synthesis_ready"] is True
    assert result["completion_gate_passed"] is False


def test_completed_run_is_not_a_cross_run_semantic_cache(tmp_path):
    store, root = _setup(tmp_path)
    write_node(_claim(outcome="Needs model"), store / "claims" / "c_1.json")
    first = run_normalize(store, FakeNormalizer(), vocab_root=root)
    assert first["explicit_unmapped"] == 1
    second_normalizer = FakeNormalizer(by_label={"Needs model": {
        "code": "out", "confidence": 1.0, "proposed_new": None}})
    second = run_normalize(store, second_normalizer, vocab_root=root)
    assert second["resumed_fields"] == 0
    assert read_node(store / "claims" / "c_1.json").outcome.code == "out"


def test_interrupted_compatible_run_resumes_but_completed_rerun_does_not(tmp_path, monkeypatch):
    store, root = _setup(tmp_path)
    write_node(_claim(), store / "claims" / "c_1.json")
    import living_evidence.tools.pipeline.normalize_run as module
    real_write = module.write_node
    monkeypatch.setattr(module, "write_node", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        run_normalize(store, FakeNormalizer(), vocab_root=root)
    monkeypatch.setattr(module, "write_node", real_write)
    resumed = run_normalize(store, FakeNormalizer(), vocab_root=root)
    assert resumed["resumed_fields"] == 3
    completed_rerun = run_normalize(store, FakeNormalizer(), vocab_root=root)
    assert completed_rerun["resumed_fields"] == 0


def test_interrupted_incompatible_configuration_is_not_resumed(tmp_path, monkeypatch):
    store, root = _setup(tmp_path)
    write_node(_claim(), store / "claims" / "c_1.json")
    import living_evidence.tools.pipeline.normalize_run as module
    real_write = module.write_node
    monkeypatch.setattr(module, "write_node", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        run_normalize(store, FakeNormalizer(), vocab_root=root)
    monkeypatch.setattr(module, "write_node", real_write)
    result = run_normalize(
        store, FakeNormalizer(), vocab_root=root,
        run_config={"resilience": {"max_attempts": 3}})
    assert result["resumed_fields"] == 0


def test_interrupted_full_run_is_not_resumed_by_selected_claim_batch(tmp_path, monkeypatch):
    store, root = _setup(tmp_path)
    write_node(_claim("c_1"), store / "claims" / "c_1.json")
    write_node(_claim("c_2"), store / "claims" / "c_2.json")
    import living_evidence.tools.pipeline.normalize_run as module
    real_write = module.write_node
    monkeypatch.setattr(
        module, "write_node",
        lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        run_normalize(store, FakeNormalizer(), vocab_root=root)
    full_run_id = load_work_ledger(store)["active_run_id"]

    monkeypatch.setattr(module, "write_node", real_write)
    selected = run_normalize(
        store, FakeNormalizer(), vocab_root=root, claim_ids={"c_1"})

    assert selected["normalization_scope"] == "selected_claims"
    assert selected["claims_selected"] == 1
    assert selected["resumed_fields"] == 0
    assert selected["pending_fields"] == 0
    assert selected["proposal_pool"]["pool_id"] != full_run_id


def test_interrupted_selected_batch_resumes_only_the_same_selection(tmp_path, monkeypatch):
    store, root = _setup(tmp_path)
    write_node(_claim("c_1"), store / "claims" / "c_1.json")
    write_node(_claim("c_2"), store / "claims" / "c_2.json")
    import living_evidence.tools.pipeline.normalize_run as module
    real_write = module.write_node
    monkeypatch.setattr(
        module, "write_node",
        lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        run_normalize(
            store, FakeNormalizer(), vocab_root=root, claim_ids={"c_1"})
    selected_run_id = load_work_ledger(store)["active_run_id"]

    monkeypatch.setattr(module, "write_node", real_write)
    resumed = run_normalize(
        store, FakeNormalizer(), vocab_root=root, claim_ids={"c_1"})

    assert resumed["resumed_fields"] == 3
    assert resumed["proposal_pool"]["pool_id"] == selected_run_id


def test_work_ledger_journal_replays_and_compacts(tmp_path):
    ledger = {"schema_version": 1, "entries": {"old": {"disposition": "pending"}}}
    save_work_ledger(tmp_path, ledger)
    append_work_ledger_entry(
        tmp_path, "old", {"disposition": "vocab_matched", "code": "p1"})
    append_work_ledger_entry(
        tmp_path, "new", {"disposition": "explicit_unmapped", "code": None})
    journal = tmp_path / "_audit" / "normalization-work-ledger.jsonl"
    # A torn last record is ignored; every prior complete record remains usable.
    with journal.open("a", encoding="utf-8") as handle:
        handle.write('{"schema_version": 1')
    recovered = load_work_ledger(tmp_path)
    assert recovered["entries"]["old"]["code"] == "p1"
    assert recovered["entries"]["new"]["disposition"] == "explicit_unmapped"
    save_work_ledger(tmp_path, recovered)
    assert not journal.exists()
    assert load_work_ledger(tmp_path) == recovered


def test_normalize_uses_bounded_full_ledger_snapshots(tmp_path, monkeypatch):
    store, root = _setup(tmp_path)
    for i in range(12):
        write_node(_claim(f"c_{i}"), store / "claims" / f"c_{i}.json")
    import living_evidence.tools.pipeline.normalize_run as module
    real_save = module.save_work_ledger
    calls = []

    def counted_save(*args, **kwargs):
        calls.append(1)
        return real_save(*args, **kwargs)

    monkeypatch.setattr(module, "save_work_ledger", counted_save)
    result = run_normalize(store, FakeNormalizer(), vocab_root=root)
    assert result["claims_coded"] == 12
    assert len(calls) == 3  # run metadata, complete work plan, final compaction
    assert not (store / "_audit" / "normalization-work-ledger.jsonl").exists()
    assert not (store / "_audit" / "normalization-semantic-cache.jsonl").exists()
    assert not any((store / "_audit" / "proposal-pools").glob("*.jsonl"))


def test_prior_code_retained_during_outage_is_visible_and_incomplete(tmp_path):
    store, root = _setup(tmp_path)
    claim = _claim(outcome="unreachable wording").model_copy(update={
        "outcome": Facet(label="unreachable wording", code="out")})
    write_node(claim, store / "claims" / "c_1.json")
    result = run_normalize(
        store, FakeNormalizer(raise_on={"unreachable wording"}), vocab_root=root)
    assert read_node(store / "claims" / "c_1.json").outcome.code == "out"
    assert result["by_dimension"]["outcomes"]["prior_code_retained_during_outage"] == 1
    assert result["technical_complete"] is False
    assert result["synthesis_ready"] is True


def test_missing_or_stale_completion_blocks_all_direct_synthesis(tmp_path):
    store, root = _setup(tmp_path)
    write_node(_claim(), store / "claims" / "c_1.json")
    with pytest.raises(NormalizationGateError, match="missing"):
        build_canonical_questions(store)
    run_normalize(store, FakeNormalizer(), vocab_root=root)
    claim = read_node(store / "claims" / "c_1.json")
    write_node(claim.model_copy(update={"outcome": Facet(label="Changed", code="out")}),
               store / "claims" / "c_1.json")
    with pytest.raises(NormalizationGateError, match="changed"):
        build_canonical_questions(store)


def test_override_requires_reason_and_is_audited_and_watermarked(tmp_path):
    store, _ = _setup(tmp_path)
    write_node(_claim(), store / "claims" / "c_1.json")
    with pytest.raises(NormalizationGateError, match="reason"):
        build_canonical_questions(store, allow_incomplete=True)
    result = build_canonical_questions(
        store, allow_incomplete=True, override_reason="time-limited exploratory review")
    assert result["watermark"].startswith("INCOMPLETE NORMALIZATION")
    audit = json.loads((store / "_audit" / "normalization-overrides.json").read_text(
        encoding="utf-8"))
    assert audit[-1]["reason"] == "time-limited exploratory review"
    dashboard = build_dashboard(store)
    assert dashboard["watermark"].startswith("INCOMPLETE NORMALIZATION")
    html = (store / "dashboard.html").read_text(encoding="utf-8")
    assert "INCOMPLETE NORMALIZATION — EXCLUSIONS APPLY" in html


def test_override_excludes_claims_with_missing_required_codes_instead_of_grouping_none(tmp_path):
    store, _ = _setup(tmp_path)
    claim = _claim().model_copy(update={
        "population": Facet(label="Adults", code="pop"),
        "intervention": Facet(label="GLP-1 RA", code=None),
        "outcome": Facet(label="Cancer incidence", code="out"),
        "finding": Finding(effect="RR", value=1.0, quote="RR 1.0"),
        "extraction_check": Verification(status="verified", cause="supported"),
        "content_assessment": ClaimContentAssessment(
            evidence_type="quantitative", disposition="complete"),
    })
    write_node(claim, store / "claims" / "c_1.json")
    result = build_canonical_questions(
        store, allow_incomplete=True, override_reason="partial synthesis test")
    assert result["questions"] == 0
    assert result["normalization_exclusions"] == 1
    assert result["exclusion_counts"]["normalization:required_pico_not_coded"] == 1
