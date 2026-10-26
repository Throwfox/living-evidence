# GLP-1 cancer claim curation

## Purpose

This curation layer reduces the active claim set used by review, normalization,
canonicalization, mismatch analysis, fidelity checks, and the dashboard while
preserving every extracted claim and its provenance in the authoritative
`claims/` directory.

## Policy

The active claim set contains protocol-specific claims that meet the existing
minimum-content and verification policy and have an analysis role of primary,
secondary, or subgroup. The policy also removes an estimate when claim-owned
analysis metadata or the supporting finding quote explicitly identifies it as
pre-matching, pre-PSM, before matching, or unmatched.

Sensitivity analyses remain in the raw store and receive an
`excluded_analysis_role` disposition in the curation receipt. Exact duplicates
are consolidated only when their complete scientific payloads agree. Claims
with the same PICO fields across different time points, models, subgroups, or
effect estimates remain separate.

## Isolated-store result

| Measure | Count |
| --- | ---: |
| Raw claims retained for audit | 1,663 |
| Active curated claims | 1,286 |
| Claims removed from the active set | 377 |
| Reduction | 22.67% |

Dispositions for the 377 claims removed from the active set:

| Disposition | Count |
| --- | ---: |
| Existing scientific eligibility/quality policy | 367 |
| Explicit pre-matching estimate | 7 |
| Excluded analysis role (`sensitivity`) | 3 |
| Exact duplicate consolidation | 0 |

The existing-policy group contains 143 out-of-scope claims, 124 unsupported
claims, 64 claims with insufficient content, 25 verification mismatches, and
11 claims with uncertain protocol relevance.

The active role distribution is 524 primary, 751 secondary, and 11 subgroup
claims. The raw role distribution is 620 primary, 1,010 secondary, 23 subgroup,
and 10 sensitivity claims.

## Provenance and reversibility

Applying curation writes retained byte-for-byte claim copies to
`curated_claims/`, a complete per-claim lineage receipt under
`_audit/claim-curation/`, and the small active-set manifest
`claim-curation.json`. Every receipt records the source path, source SHA-256,
disposition, reason, analysis role, and active claim identifier. Removing or
deactivating the manifest restores consumers to the raw claim directory.

## Acceptance

- Five dedicated curation tests passed.
- Forty-eight curation and downstream-consumer integration tests passed.
- Source compilation and whitespace validation passed.
- The isolated-store receipt reconciles all 1,663 raw claims exactly once.
- Production activation remains scheduled after the authorized full-text
  recovery run so newly extracted claims enter the same final curation pass.
