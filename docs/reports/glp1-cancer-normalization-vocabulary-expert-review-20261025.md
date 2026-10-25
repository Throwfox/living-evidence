# GLP-1 cancer normalization vocabulary expert review package

## Purpose

This package converts the frozen normalization proposal pool into an expert-operable review queue. It supports a controlled, versioned vocabulary update after domain review.

## Frozen source

- Checkpoint: `normalize/v8`
- Normalization run: `normalize-20261002T185626Z-2ab96fad`
- Review unit: one run-local vocabulary proposal
- Published vocabulary mutation during the run: none

## Reconciled counts

| Measure | Count |
| --- | ---: |
| Proposal-pool records | 1,261 |
| Expert-review rows | 1,260 |
| Review-pending proposals | 1,024 |
| Quarantined proposals | 236 |
| Settled exact-reuse record excluded from review | 1 |
| Recorded proposal occurrences | 4,894 |
| Claims referencing one or more proposals | 1,530 |
| Studies with proposal-linked claims | 56 |
| Claims in the current UI-exclusive governance category | 297 |

The UI count and the proposal count use different units. The UI assigns each claim to one mutually exclusive review category after higher-priority states have been evaluated. The expert workbook contains the complete terminology-decision queue from the active proposal pool.

## Workbook contents

The `Summary` sheet records source identity, reconciled counts, the review workflow, and decision definitions.

The `Expert Review` sheet contains one row per actionable proposal. It includes:

- proposal identity, dimension, proposed code, label, synonyms, definition, and external identifiers;
- occurrence, claim, and study counts;
- representative source phrases, claim IDs, and study titles;
- recorded candidate relations to existing concepts;
- deterministic triage priority and suggested action;
- editable expert decision, approved code, approved label, approved dimension, reviewer, date, and notes fields.

## Suggested review sequence

1. Review Tier 1 rows, sorted by occurrence count.
2. Confirm deterministic exact mappings to validated concepts.
3. Resolve quarantined and potentially composite proposals.
4. Review lower-frequency new concepts by dimension.
5. Resolve disagreements through a second clinical or terminology reviewer.
6. Generate and validate a versioned vocabulary delta from completed expert decisions.

The workbook keeps expert inputs separate from source evidence and algorithmic suggestions. Completed decisions can feed the existing vocabulary reconciliation and promotion workflow.
