# GLP-1 Cancer Existing-Vocabulary Reconciliation

Date: 2026-10-26 (America/Indianapolis)  
Production store: `/srv/living-evidence/stores/glp1-cancer-imported`  
Vocabulary release: `vocab-2026-10-26-grounded-960923b53b1f`

## Purpose

This operation performed the first semantic-governance step after proposal
lineage recovery. It compared every active proposal reference with the current
405-term frozen vocabulary using exact normalized code, preferred-label, and
synonym matching. A proposal was automatically resolved only when all matching
evidence identified one vocabulary code. Quarantined proposals and ambiguous
matches remained pending.

## Results

| Measure | Count |
| --- | ---: |
| Active proposal IDs assessed | 2,467 |
| Unique deterministic matches | 491 |
| Ambiguous proposals retained | 65 |
| Quarantined proposals retained | 280 |
| Unmatched proposals retained | 1,631 |
| Proposal references resolved | 3,744 |
| Active claim files updated | 863 |
| Pending active proposal IDs before | 2,244 |
| Pending active proposal IDs after | 1,945 |
| Protocol-specific claims semantically blocked before | 1,314 |
| Protocol-specific claims semantically blocked after | 1,314 |

The blocked-claim count remained stable because every affected claim still has
at least one unresolved core PICO proposal. Later duplicate consolidation,
BioPortal crosswalk, and expert adjudication will address those remaining
proposal IDs.

## Acceptance

- The active claim population remained 1,415 before and after.
- Source/scientific payload hashes matched for every active claim. The aggregate
  fingerprint remained
  `d87bdf49f6981aae2e472e82f20e31363225ccdf3f0c0f762979ac2591c31662`.
- The current vocabulary fingerprint remained
  `960923b53b1f74453c6ab3e318fe623dd528af4338031bdc1ace9be5296d6cf9`.
- Proposal integrity checked 6,136 remaining references with zero orphans.
- Normalization technical completion passed with 371 of 371 applicable field
  records complete and zero persistence failures.
- The production receipt is stored under
  `_audit/vocabulary-reconciliation/vocab-reconcile-20261027T030447Z.json`.
- The accepted state is stored in checkpoint `normalize/v4`.

The implementation uses an auditable dry-run/apply contract, transactionally
restores claim and completion files after an application failure, and keeps all
ambiguous, quarantined, and unmatched records available for the next stages.
