# GLP-1 cancer normalization vocabulary triage package

## Purpose

This package converts the frozen normalization proposal pool into distinct operational queues. Domain experts receive the frequent unresolved vocabulary candidates. Engineering and data-governance work remains in internal queues. Every proposal retains its source and BioPortal evidence.

## Frozen source

- Checkpoint: `normalize/v8`
- Normalization run: `normalize-20261002T185626Z-2ab96fad`
- Review unit: one run-local vocabulary proposal
- Publication-review frequency threshold: 5 occurrences
- Published vocabulary mutation during triage: none

## Reconciled counts

| Operational queue | Records |
| --- | ---: |
| Auto-resolved grounded mapping | 121 |
| Expert priority review | 53 |
| Pipeline remediation | 236 |
| Automatic duplicate merge | 1 |
| Structured-expression reprocessing | 595 |
| Data-source registry | 36 |
| Run-local provisional term | 219 |
| **Total** | **1,261** |

The queues are mutually exclusive and exhaustive. The expert priority queue represents 4.2% of the proposal pool. The 1,261 records account for 4,895 recorded proposal occurrences.

## Triage policy

The routing order is deterministic:

1. A local exact reuse or conservative BioPortal exact/canonical label alignment enters `Auto-resolved` when the proposal has no quarantine state, conflict, or explicit composite parts.
2. A quarantined proposal or proposal with recorded conflicts enters `Pipeline remediation`.
3. A repeated canonical label within the same dimension enters `Automatic duplicate merge` after one leader is retained.
4. Data-source names enter `Data-source registry`.
5. Population descriptions, outcome-plus-measure expressions, confounder-plus-context expressions, conjunctions, contrasts, and explicit composites enter `Structured-expression reprocessing`.
6. Remaining candidates with at least five recorded occurrences enter `Expert priority review`.
7. Remaining lower-frequency candidates stay as `Run-local provisional terms` for provenance and later reconsideration.

This policy assigns scientific vocabulary decisions to experts and assigns data-modeling, collision repair, deduplication, and registry work to the appropriate internal process.

## BioPortal evidence

The package reuses 2,528 recorded BioPortal lookups from the paired normalization run. Historical evidence is linked to all proposal records through conservative label canonicalization. The saved evidence cache also contains strict exact-match results and dereferenced ontology metadata, including preferred labels, synonyms, definitions, ontology acronyms, and external identifiers.

Formatting-equivalent matches normalize Unicode dash variants, whitespace, case, and simple punctuation while retaining numbers and comparison symbols. The auto-resolved sheet preserves the evidence supporting every grounded mapping.

## Workbook contents

### Summary

Shows the seven operational queues, reconciled totals, the expert-review share, and the workflow.

### Expert Priority

Contains 53 frequent unresolved candidates. Experts record Yes or No for the recommended action and explain each No decision. The sheet includes the proposed term, dimension, existing-vocabulary comparison, source example, frequency, BioPortal evidence, proposed code, and proposal identifier.

### Auto-resolved

Contains 121 grounded mappings supported by local exact reuse or conservative BioPortal evidence. The sheet serves as the mapping receipt and preserves the local code and external ontology evidence.

### Internal Actions

Contains pipeline remediation, deterministic duplicate merging, structured-expression reprocessing, and data-source registry work. These records are assigned to engineering or data governance.

### Provisional Terms

Contains 219 unresolved candidates occurring fewer than five times. They remain available inside the run and can return to publication review when frequency or external evidence increases.

### Audit Details

Preserves all 1,261 proposal records with queue assignment, source evidence, BioPortal evidence, local status, occurrence counts, conflicts, duplicate grouping, claim identifiers, and study titles.

## Review sequence

1. Experts review the 53 rows in `Expert Priority`.
2. Engineering resolves the items in `Internal Actions` by action queue.
3. The team retains `Provisional Terms` as run-local concepts and monitors their accumulation.
4. Completed expert decisions and validated internal actions feed a versioned vocabulary delta.
5. The team validates the delta before publication to the shared vocabulary.
