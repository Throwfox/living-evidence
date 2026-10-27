# GLP-1 cancer vocabulary governance and synthesis-readiness report

Date: 2026-10-27 (America/Indianapolis)  
Production store: `/srv/living-evidence/stores/glp1-cancer-imported`

## Scope

This report records the post-recovery normalization governance result and the
software repairs applied before canonicalization and clustering. The scientific
claim payload remains unchanged. The current vocabulary stays frozen at 405
published terms while expert decisions are pending.

## Active vocabulary-review population

The production snapshot contains 1,703 active proposal IDs referenced 6,050
times by active claims. Triage uses the active-reference ledger, so historical
occurrences retained for provenance do not inflate current workload counts.

| Queue | Proposal IDs |
| --- | ---: |
| Expert priority | 142 |
| Auto-resolved | 32 |
| Automatic duplicate merge | 12 |
| Data-source registry | 59 |
| Structured reprocessing | 752 |
| Run-local provisional terms | 426 |
| Pipeline remediation | 280 |
| **Total** | **1,703** |

The frozen production package is stored under
`_audit/vocabulary-review/vocab-review-20261027T035716Z/`. The companion expert
workbook is
`outputs/normalization-vocabulary-review-20261027/glp1-cancer-normalization-vocabulary-expert-review-20261027.xlsx`.

The workbook contains a 142-row expert decision sheet and separate receipts for
auto-resolved, internal-action, provisional, and audit-detail records. Decision
cells use controlled values for approval, rejection, redirection, and deferral.

## Current normalization boundary

- Active vocabulary: 405 terms.
- Vocabulary version: `vocab-2026-10-26-grounded-960923b53b1f`.
- Vocabulary fingerprint:
  `960923b53b1f74453c6ab3e318fe623dd528af4338031bdc1ace9be5296d6cf9`.
- Active claims: 1,415.
- Protocol-specific claims requiring semantic adjudication: 1,314.
- Pending or quarantined active proposal IDs before later reconciliations:
  2,244.
- Active proposal IDs represented in the frozen current review snapshot: 1,703.

The Completion Gate remains blocked for formal synthesis until the expert
decisions are incorporated into a versioned vocabulary delta and normalization
is recomputed. Existing safe mappings, duplicate consolidation, and BioPortal
crosswalk reconciliation have already been applied. The current expert-review
boundary protects the shared vocabulary from unreviewed semantic publication.

## Canonicalization repair — SYN-001

Canonical questions now record independent states for:

- code validation;
- P/I/C/O completeness;
- formal-synthesis eligibility;
- explicit formal-synthesis exclusion reasons.

Incomplete questions remain auditable in the store. Missing required P/I/C/O
codes and provisional codes produce visible exclusions from formal synthesis.
Legacy canonical-question records receive safe derived values when loaded.

## Distance and clustering repair — SYN-002

Every required P/I/C/O axis participates in the comparability decision. A pair
with an unknown required axis is marked incomparable and receives no aggregate
distance. Its axis data and reasons remain in the audit output. Formal clusters
include only questions whose formal-synthesis eligibility gate passed, and the
cluster artifact lists every excluded question with its reasons.

This prevents missing facets from reducing a distance denominator and creating
an artificially close pair.

## Effect-direction repair — SYN-003

Direction is derived from a controlled effect-measure registry containing the
measure scale, null value, orientation, and uncertainty rule. The registry
currently covers common ratio, difference, correlation, and absolute-risk-
reduction measures. Unknown measures remain indeterminate. A confidence
interval containing the null produces `uncertain`; it does not produce a
no-effect conclusion. The comparison artifact retains both the derived
direction and the full assessment reason.

## Verification

- Focused canonicalization and clustering suite: 45 passed.
- Full Windows suite outside the restricted sandbox: 1,109 passed and 1 skipped.
- One additional test could not create a Windows directory symlink because the
  host account lacks the required symlink privilege (WinError 1314); application
  code was not reached by that failure.
- Production service restarted successfully and `/login` returned HTTP 200
  locally and publicly.
- Production smoke checks confirmed that a missing comparator makes a question
  incomplete and ineligible, and that an odds ratio whose interval includes
  1.0 receives the `uncertain` direction.

## Current production state and next execution boundary

The repaired software is deployed. The current production store contains zero
materialized canonical-question records and no mismatch or cluster artifact, so
the downstream scientific stages have not yet been run on this store. After
expert vocabulary review, the next sequence is:

1. publish the approved versioned vocabulary delta;
2. rerun normalization and recompute the Completion Gate;
3. run canonicalization with the new completeness and formal-eligibility fields;
4. run distance mapping and formal clustering;
5. inspect excluded-question counts, incomparable pairs, effect-direction
   assessments, and the resulting dashboard inputs.

