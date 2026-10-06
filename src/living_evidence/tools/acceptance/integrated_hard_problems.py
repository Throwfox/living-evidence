"""Read-only/copy acceptance for EXT-002 and NOR-005/006/010."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from living_evidence.tools.claims.hierarchy import (
    hierarchy_integrity, materialize_hierarchy,
)
from living_evidence.tools.normalize.semantic_registry import (
    build_semantic_release, graph_integrity, inventory_report,
    occurrence_migration_dry_run, project_dimensions, write_review_package,
)


def _fingerprints(paths) -> dict[str, str]:
    return {str(path): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(paths)}


def run_acceptance(*, source_store: str | Path, migrated_store: str | Path,
                   snapshot_vocab: str | Path, baseline_vocab: str | Path,
                   report_path: str | Path) -> dict:
    source_store, migrated_store = Path(source_store), Path(migrated_store)
    snapshot_vocab, baseline_vocab = Path(snapshot_vocab), Path(baseline_vocab)
    source_claim_paths = list((source_store / "claims").glob("c_*.json"))
    vocab_paths = [snapshot_vocab / f"{dimension}.json" for dimension in (
        "populations", "interventions", "comparators", "outcomes",
        "data_sources", "confounders")]
    before = {**_fingerprints(source_claim_paths), **_fingerprints(vocab_paths)}

    migration = materialize_hierarchy(source_store, migrated_store)
    hierarchy = hierarchy_integrity(migrated_store)
    inventory = inventory_report(snapshot_vocab, baseline_vocab)
    release = build_semantic_release(snapshot_vocab)
    semantic_integrity = graph_integrity(release)
    review_path = Path(report_path).with_name("semantic-reconciliation-review.json")
    write_review_package(review_path, release)
    mapping = occurrence_migration_dry_run(migrated_store, release)
    projection_a = project_dimensions(release)
    projection_b = project_dimensions(release)
    after = {**_fingerprints(source_claim_paths), **_fingerprints(vocab_paths)}

    checks = {
        "source_store_unchanged": before == after,
        "claim_count_preserved": migration["claims"] == len(source_claim_paths),
        "hierarchy_integrity": hierarchy["passed"],
        "semantic_graph_integrity": semantic_integrity["passed"],
        "complete_vocab_inventory": inventory["complete_inventory"],
        "all_provisional_in_scope": (
            inventory["totals"]["provisional"]
            == inventory["totals"]["run_addition"]
               + inventory["totals"]["legacy_provisional"]),
        "projection_byte_stable": projection_a == projection_b,
        "claim_migration_dry_run": not mapping["claims_mutated"],
        "active_vocabulary_unchanged": not mapping["active_vocabulary_mutated"],
        "semantic_publication_disabled": not release.publication_enabled,
    }
    report = {
        "schema_version": 1, "mode": "integrated_copy_and_read_only_acceptance",
        "passed": all(checks.values()), "checks": checks,
        "migration": migration, "hierarchy_integrity": hierarchy,
        "inventory": inventory, "semantic_integrity": semantic_integrity,
        "mapping_dry_run": mapping,
        "semantic_release": {"release_id": release.release_id,
                             "review_package": str(review_path),
                             "publication_enabled": release.publication_enabled},
        "source_fingerprints_before": before,
        "source_fingerprints_after": after,
        "scientific_automation_acceptance": {
            "passed": False,
            "reason": "requires frozen stratified dual-human reference and calibration",
            "publication_enabled": False,
        },
    }
    target = Path(report_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                      encoding="utf-8")
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-store", required=True)
    parser.add_argument("--migrated-store", required=True)
    parser.add_argument("--snapshot-vocab", required=True)
    parser.add_argument("--baseline-vocab", required=True)
    parser.add_argument("--report", required=True)
    args = parser.parse_args(argv)
    report = run_acceptance(
        source_store=args.source_store, migrated_store=args.migrated_store,
        snapshot_vocab=args.snapshot_vocab, baseline_vocab=args.baseline_vocab,
        report_path=args.report)
    print(json.dumps({"passed": report["passed"], "checks": report["checks"],
                      "report": args.report}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
