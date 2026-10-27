# GLP-1 cancer grounded vocabulary release — 2026-10-26

## Scope

This release applies the conservative publication checks to the 121 records in
the `Auto-resolved` queue of the frozen normalization vocabulary review package.
The source normalization run, proposal identifiers, occurrence counts, and
BioPortal evidence remain linked in the publication receipt.

## Review result

| Disposition | Records |
| --- | ---: |
| Published as validated vocabulary entries | 111 |
| Existing local exact reuse | 1 |
| Same grounded concept merged with full provenance | 1 |
| Deferred for expert confirmation | 8 |
| **Auto-resolved records reviewed** | **121** |

The 111 published entries cover 985 recorded proposal occurrences. The release
adds 70 observed, unambiguous source aliases. Four aliases shared by multiple
concepts were omitted from deterministic matching.

### Published by dimension

| Dimension | Added entries |
| --- | ---: |
| Comparators | 3 |
| Confounders | 83 |
| Interventions | 5 |
| Outcomes | 20 |
| **Total** | **111** |

The active vocabulary now contains 405 entries: 50 populations, 25
interventions, 18 comparators, 146 outcomes, 22 data sources, and 144
confounders.

## Deferred records

Six records returned multiple current SNOMED CT identifiers and remain pending
until an expert selects the intended identifier:

- pregnancy status;
- malignant melanoma incidence;
- LDL cholesterol;
- monoclonal gammopathy;
- history of surgery;
- myeloid leukemia incidence.

Two records for primary biliary cirrhosis/cholangitis share the same grounded
concept and use competing labels. They remain pending for a preferred-label
decision.

The existing population concept `t2d-incident-dialysis-obese` was confirmed as
an exact local reuse. The hepatic-cirrhosis proposal was merged into the
grounded `cirrhosis` entry, with its observed labels retained where they were
unambiguous.

## Publication controls

- Source vocabulary fingerprint: `016edda3bbd9ff1f103836a86233d2c3072fe6b587a0fe8cd1268b4b9abbaeb2`
- Active version: `vocab-2026-10-26-grounded-960923b53b1f`
- Active fingerprint: `960923b53b1f74453c6ab3e318fe623dd528af4338031bdc1ace9be5296d6cf9`
- Publication delta: `vd_grounded_54d75992e68ea561560e`
- Atomic activation: `vocab/.vocab-manifest.json`
- Full decision and provenance receipt:
  `outputs/normalization-vocabulary-review-20261026/grounded-vocabulary-publication-package.json`

The 53 records in the `Expert Priority` queue remain pending. This release does
not publish them.

The collision check found zero new deterministic alias collisions. Three
pre-existing shared aliases among the GLP-1RA-type confounder entries remain
unchanged and continue to resolve as ambiguous misses under the current safe
matching policy.
