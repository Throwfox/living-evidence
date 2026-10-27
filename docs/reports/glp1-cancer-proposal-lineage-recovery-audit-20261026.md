# GLP-1 Cancer Proposal-Lineage Recovery Audit

Date: 2026-10-26 (America/Indianapolis)  
Production store: `/srv/living-evidence/stores/glp1-cancer-imported`  
Audit mode: read-only

## Purpose

This audit investigated the 6,062 proposal-reference failures reported by the
all-store Completion Gate after incremental normalization run
`normalize-20261027T020247Z-6182955d`. It traced each active claim reference to
compacted proposal pools, append-only proposal journals, historical local run
artifacts, the raw claim layer, and the curated claim layer.

## Audited population

| Measure | Count |
| --- | ---: |
| Active claims | 1,415 |
| Checked proposal references | 9,880 |
| References resolved by the published vocabulary | 2,364 |
| References resolved by compacted proposal pools | 1,454 |
| Initially reported orphan references | 6,062 |
| Distinct initially reported proposal IDs | 1,660 |
| Active claims touched by those references | 768 |
| Studies touched by those references | 55 |

The affected references are distributed across populations (768),
interventions (518), comparators (725), outcomes (682), data sources (447), and
confounders (2,922).

## Finding 1: append-only journals retain 6,057 references

Two protected production audit journals contain the original proposal records:

| Journal | Valid update lines | Malformed lines |
| --- | ---: | ---: |
| `normalize-20261024T195908Z-039a18b8.jsonl` | 9,615 | 0 |
| `normalize-20261027T004741Z-353c12f3.jsonl` | 6,260 | 0 |

The journals contain 2,379 distinct proposal IDs. Exact ID, dimension, status,
and effective-code validation recovered 1,655 of the 1,660 reported IDs,
covering 6,057 of the 6,062 references. Multiple journal versions of the same
ID have consistent semantic content. Their retained review states are:

| State | Distinct recovered proposal IDs |
| --- | ---: |
| `review_pending` | 1,568 |
| `quarantined` | 87 |

The proposal records therefore remain available with their source labels,
entries, model/configuration identities, occurrences, timestamps, and review
states.

## Finding 2: the integrity loader skipped journal files

`ProposalPool.save()` writes crash-safe updates to a sibling `.jsonl` journal.
`ProposalPool.compact()` materializes the final `.json` pool and removes the
journal at the end of a completed normalization run. The two historical runs
retained journals without companion compacted pools.

The all-store readers in `proposal_integrity()` and
`_pending_active_proposal_ids()` currently enumerate `*.json` pool files. They
therefore omitted the valid records stored in `*.jsonl`. This file-selection
gap produced 6,057 false orphan classifications and understated the inherited
semantic-review obligations.

## Finding 3: five curated references require targeted repair

Five curated-claim references have no record under their current proposal ID.
Each reference remains internally consistent on one dimension, one code, one
field, and one claim.

Four have an exact dimension-and-code record in the journal under the raw
claim's earlier proposal ID. They can be relinked while preserving the original
proposal record:

| Curated proposal ID | Dimension | Code | Recoverable journal proposal ID |
| --- | --- | --- | --- |
| `p_82cc4ae5feaa7e4868491fc5` | confounders | `educational-socioeconomic-parameters` | `p_05a9e6b5af4e232b2f4a2be0` |
| `p_8633eb17265bc2bfbaa886bd` | outcomes | `gastric-cardia-cancer` | `p_d2aa7848d16bd01f9d7c2322` |
| `p_b41c6cefc2bfdc0d830bc6c4` | outcomes | `rd-overall-cancer-incidence-100pt-10yr` | `p_4e1fc74b34535c699081e81c` |
| `p_d77a609d833e64931c0ed649` | outcomes | `pancreatic-cancer-risk` | `p_6c14373d2d943465b41a72bd` |

One curated population field uses an updated code and has no equivalent pool
record:

- claim: `c_67cb5dcf25`
- proposal ID: `p_999a320a3646bc3825fe9bee`
- code: `adults-t2dm-glp1ra-or-su-initiators-scandinavia-censored-dpp4i`
- label: `Adults with type 2 diabetes initiating GLP-1-receptor agonists or
  sulfonylureas in Scandinavia (censored at DPP4 inhibitor use)`

This final record can be reconstructed from the active claim with a dedicated
recovery provenance block and `review_pending` status. The reconstruction will
record that the original model decision payload is unavailable.

## Historical workspace cross-check

The audit also scanned 154 proposal-pool artifacts under `dai/`, representing
22 unique file contents, 13,611 records across those contents, and 3,159 unique
historical proposal IDs. Those earlier artifacts contain no exact match for the
1,660 production IDs. They provided 179 consistent dimension-and-code semantic
matches covering 524 references. The newer production journals provide the
stronger exact recovery source and retain the relevant original provenance.

## Recovery plan

1. Create a checksummed snapshot of the current store and active checkpoint.
2. Replay the two JSONL journals into a versioned recovered proposal pool while
   retaining the original journals unchanged.
3. Relink the four curated references to their exact journal proposal IDs.
4. Add one explicitly marked reconstructed `review_pending` record for
   `p_999a320a3646bc3825fe9bee`.
5. Add one shared proposal-pool reader that replays compacted JSON plus valid
   JSONL journals; use it in integrity checks and pending-proposal counting.
6. Add regression tests for interrupted runs, journal-only historical pools,
   curated-reference relinking, malformed journal lines, and duplicate journal
   updates.
7. Run proposal integrity, Completion Gate, store-integrity checks, and
   checkpoint creation. Acceptance requires zero orphan references and an
   unchanged active claim count and scientific payload.

The repaired store will retain all semantic-review and quarantine obligations.
The Completion Gate will recompute their current counts after lineage recovery.

## Current status

Recovery was applied and accepted on 2026-10-26 (America/Indianapolis). Before
the write, the complete 3.3 GB store was archived as
`glp1-cancer-imported-pre-lineage-recovery-20261026.tar.gz` (486 MB compressed,
SHA-256 `0250c0f980f13c6c9df2f3288f68435f3103638d33dbf887f9a73e1a2a254141`).

The recovery materialized 1,659 records in one versioned pool. It changed the
`proposal_refs` maps in three claim files, comprising four exact relinks and one
explicitly documented reconstruction. The shared reader now replays compacted
JSON pools and valid JSONL journals. Historical quarantined records accept both
their original entry code and their isolated quarantine code as lineage-valid;
both representations retain the same semantic-review obligation.

Acceptance results:

| Check | Result |
| --- | --- |
| Proposal references checked | 9,880 |
| Orphan references | 0 |
| Active claims before / after | 1,415 / 1,415 |
| Scientific-field fingerprint before / after | `8eb94d86579ed480974dafe2eaeb834801a24efbbe7f38f4c4aff5de79a13c7b` / same |
| Vocabulary fingerprint before / after | `960923b53b1f74453c6ab3e318fe623dd528af4338031bdc1ace9be5296d6cf9` / same |
| Original journal hashes | unchanged |
| Normalization technical completion | passed |
| Pending active proposal IDs | 2,244 |
| Protocol-specific claims requiring semantic adjudication | 1,314 |
| Synthesis readiness | blocked pending semantic adjudication |
| Recovery checkpoint | `normalize/v3` |

The Completion Gate now reports the remaining semantic-governance work without
the 6,062 resolved lineage failures. The recovery receipt and refreshed gate
are stored under `_audit/lineage-recovery/` in the production store.

