import hashlib
import json

from living_evidence.tools.acceptance.paired_normalization_replay import (
    seed_paired_fallback_replay,
)
from living_evidence.tools.normalize.governance import DIMENSIONS, vocabulary_identity
from living_evidence.tools.normalize.resilience import load_work_ledger, save_work_ledger


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def test_exact_paired_failure_can_be_replayed_without_backend(tmp_path):
    vocab = tmp_path / "vocab"
    vocab.mkdir()
    for dimension in DIMENSIONS:
        _write(vocab / f"{dimension}.json", [])
    vocab_id = vocabulary_identity(vocab, DIMENSIONS)

    store = tmp_path / "target"
    store.mkdir()
    label = "Specific study population"
    label_hash = hashlib.sha256(label.encode()).hexdigest()
    target = {
        "work_key": "target-work", "run_id": "paired-run", "claim_id": "c_1",
        "claim_identity": "ck_1", "field_path": "population",
        "dimension": "populations", "label_sha256": label_hash,
        "normalized_label": label.casefold(), "config_fingerprint": "config-1",
        "vocabulary_fingerprint": vocab_id["fingerprint"],
        "disposition": "circuit_open", "code": None,
        "failure": {"failure_type": "circuit_open"},
    }
    save_work_ledger(store, {
        "schema_version": 1,
        "active_run_id": "paired-run",
        "active_config_fingerprint": "config-1",
        "active_vocabulary_fingerprint": vocab_id["fingerprint"],
        "entries": {"target-work": dict(target)},
    })
    baseline = {
        **target, "work_key": "baseline-work", "run_id": "baseline-run",
        "disposition": "proposed", "code": "specific-study-population",
        "proposal_id": "p_baseline", "failure": None,
    }
    baseline_pool = {
        "schema_version": 1, "pool_id": "baseline-run",
        "base_vocabulary": vocab_id,
        "records": {
            "p_baseline": {
                "proposal_id": "p_baseline", "status": "review_pending",
                "dimension": "populations", "source_labels": [label],
                "normalized_source_labels": [label.casefold()],
                "entry": {
                    "code": "specific-study-population", "label": label,
                    "synonyms": [], "status": "provisional",
                },
                "decision_identity": {"decision_policy_version": "normalization-decision-v2"},
            }
        },
    }
    baseline_ledger = tmp_path / "baseline-fields.json"
    baseline_pool_path = tmp_path / "baseline-pool.json"
    target_ledger = tmp_path / "target-fields.json"
    _write(baseline_ledger, [baseline])
    _write(baseline_pool_path, baseline_pool)
    _write(target_ledger, [target])

    dry = seed_paired_fallback_replay(
        target_store=store, baseline_field_ledger=baseline_ledger,
        baseline_proposal_pool=baseline_pool_path,
        target_field_ledger=target_ledger, vocab_root=vocab, apply=False,
    )
    assert dry["exact_matches"] == 1
    assert dry["errors"] == []
    assert load_work_ledger(store)["entries"]["target-work"]["disposition"] == "circuit_open"

    applied = seed_paired_fallback_replay(
        target_store=store, baseline_field_ledger=baseline_ledger,
        baseline_proposal_pool=baseline_pool_path,
        target_field_ledger=target_ledger, vocab_root=vocab, apply=True,
    )
    assert applied["applied"] == 1
    replayed = load_work_ledger(store)["entries"]["target-work"]
    assert replayed["disposition"] == "proposed"
    assert replayed["code"] == "specific-study-population"
    assert replayed["failure"] is None
    assert replayed["paired_replay"]["baseline_proposal_id"] == "p_baseline"
