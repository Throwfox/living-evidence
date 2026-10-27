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

## Current production state after downstream execution

The repaired software is deployed and the downstream integration run is
complete. Execution used the recorded incomplete-normalization override. Every
artifact retains the semantic-governance exclusions and the dashboard displays
`INCOMPLETE NORMALIZATION — EXCLUSIONS APPLY`.

| Stage | Production result |
| --- | --- |
| Canonicalization | `canonicalize/v1`; 1,262 questions; 5 formally eligible; 1,257 formally excluded; 36 incomplete |
| Mismatch and clustering | `mismatch/v1`; 10 comparable pairs; 5 clusters; 1,257 exclusions retained |
| Fidelity | `fidelity/v1`; 109 studies; 7 supported; 6 overclaim; 17 unsupported; 26 caveat omitted; 53 unjudged |
| Dashboard | 1,262 questions; 5 clusters; 10 pairs; 109 fidelity records |

The 53 unjudged fidelity records correspond to studies with no full-text claims
available for comparison. The fidelity source distribution is 50 full text,
four mixed, two abstract, and 53 without usable full-text claims.

The next semantic-governance sequence is:

1. obtain expert decisions for the 142 priority vocabulary records;
2. publish the approved versioned vocabulary delta;
3. rerun normalization and recompute the Completion Gate;
4. rerun the downstream stages and compare the eligible-question, exclusion,
   cluster, fidelity, and dashboard results with this integration baseline.

## Recoverable handoff artifact

The post-dashboard production state is frozen as `fidelity/v3` and exported as
`glp1-cancer-fidelity-v3-haoran-20261027-bundle.lecp.zip`. The bundle includes
the generated downstream artifacts and its embedded English instruction records
the blocked Completion Gate. Archive SHA-256:
`4fb8db92f112d4b7a1cfd21818e58bd3b1d17491237190916c97012ef6fe1ac0`.

