# Three-paper full-pipeline engineering comparison

Snapshot: 2026-11-27T23:23:45.152243+00:00. Running calls are not yet included in cost totals.

These previously inspected development papers are an engineering pilot. No strict recall or precision is claimed. Both arms run the production dual extractor, reconciliation, dual verification with disagreement judge, and curation. The candidate is a bundle comparison; differences cannot be attributed to one change.

## Frozen scope and configuration

Full-text acquisition entry points, OpenAlex recovery wiring, source dispositions, floats rendering, protocol-neutral prompts and cache isolation. Persistent retry queue, Europe PMC adapter, supplementary ingestion and study-context extraction are not implemented in this iteration.

Frozen candidate: `<repo>/experiments/extraction-qa/results/full_pipeline_20261127/code/candidate`. Later edits to the working copy are not represented by these runs.

Models: `anthropic/claude-haiku-4.5`, `google/gemini-3-flash-preview`; judge `anthropic/claude-sonnet-4.6`. Output token limits are identical in both arms: extraction 64000, reconciliation 64000, verification 2000. These explicit limits are part of this experiment; it is not a byte-for-byte replay of the historical provider defaults. All length-limited raw responses are retained and rejected as incomplete.

## Persisted results

Protocol-specific counts use the stored relevance.disposition. Raw includes all persisted claims; curated applies the production role/relevance/verification policy. A running worker may not have committed any claims yet; its zeros are not a final result.

| Arm | PMID | State | Raw | Protocol raw | Curated | Protocol curated | Verified raw |
|---|---|---|---:|---:|---:|---:|---:|
| baseline | 42389160 | completed | 17 | 12 | 9 | 9 | 17 |
| baseline | 39796706 | completed_with_issues | 70 | 70 | 69 | 69 | 70 |
| baseline | 41257737 | completed | 46 | 46 | 43 | 43 | 44 |
| candidate | 42389160 | completed | 38 | 38 | 37 | 37 | 37 |
| candidate | 39796706 | completed | 175 | 175 | 137 | 137 | 166 |
| candidate | 41257737 | completed | 60 | 60 | 57 | 57 | 57 |

## Stage completeness

A zero disagreement-judge call count is valid when both verifiers agree. Chunk success alone does not establish scientifically correct extraction.

| Arm | PMID | Extraction | Reconciliation | Verification | Curation | Parse failures | Truncated responses |
|---|---|---|---|---|---|---:|---:|
| baseline | 42389160 | complete | complete | complete | complete | 0 | 0 |
| baseline | 39796706 | complete | fallback_or_error | complete | complete | 0 | 1 |
| baseline | 41257737 | complete | complete | complete | complete | 0 | 0 |
| candidate | 42389160 | complete | complete | complete | complete | 0 | 0 |
| candidate | 39796706 | complete | complete | complete | complete | 0 | 0 |
| candidate | 41257737 | complete | complete | complete | complete | 0 | 0 |

## API cost

Actual cost is the amount recorded for completed paid calls. Cache replay reference cost is the original response's usage.cost summed over replayed invocations; it is not charged again and is not an independent estimate of a fresh run. Repeated replay invocations remain visible. Per-stage token usage and distinct-request reference costs are in comparison.json.

| Arm | PMID | Paid attempts | Cache replays | Actual USD | Cache reference USD | Unknown-cost calls |
|---|---|---:|---:|---:|---:|---:|
| baseline | 42389160 | 55 | 0 | 1.0545 | 0.0000 | 0 |
| baseline | 39796706 | 159 | 0 | 2.7651 | 0.0000 | 0 |
| baseline | 41257737 | 120 | 0 | 2.6619 | 0.0000 | 0 |
| candidate | 42389160 | 100 | 0 | 1.8257 | 0.0000 | 0 |
| candidate | 39796706 | 383 | 0 | 5.8920 | 0.0000 | 0 |
| candidate | 41257737 | 160 | 0 | 3.1875 | 0.0000 | 0 |

Actual completed-call cost across both arms: $17.3867. Cache replay reference amount: $0.0000.

## Source and code identity

Both arms use the same original source bytes. Rendered text and prompts can differ. Full source hashes, per-worker source recipes, code hashes and observed prompt versions are in comparison.json.

| PMID | Source SHA256 |
|---|---|
| 42389160 | `92b4ae8da44ddc7a0c3a62bb3a2bba4e64063c6dd00cbb7d1ae162d47ceb3c44` |
| 39796706 | `3c6b7d74a3c9b9107d633efbad89481a498e3d07a36f08e34dbd750434cf30a2` |
| 41257737 | `3ccf02296bf65ff4ecc5a6f775d5055047bea1f31c7590affb7861e1fafa82a8` |

Snapshot read issues: 0. Any incomplete concurrent reads are listed explicitly in comparison.json; rerun report after workers finish.
