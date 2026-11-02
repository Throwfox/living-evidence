# GLP-1 and Cancer Living Evidence Normalization Checkpoint Bundle

## 1. Bundle identity

| Item | Value |
|---|---|
| Bundle file | `glp1-cancer-normalization-haoran-20261018-bundle.lecp.zip` |
| Scope | GLP-1 receptor agonists and cancer outcomes |
| Stage | Normalization |
| Owner | Haoran |
| Bundle date | 2026-10-18 |
| Bundle format | `living-evidence-checkpoint` version 1 |
| Source run | Paired regression run conducted from 2026-10-01 to 2026-10-02 |
| Source checkpoint | `downstream_store_with_bioportal/normalize/v8` |
| Export code revision | `0e1a5173f1b91fea697b7c480af163712be01e79` |
| Recommended resume stage | `Normalize` |
| Extraction schema | Version 4 |
| Number of payload files | 7,382 |
| Payload size | 470,356,357 bytes |
| Compressed bundle size | Approximately 71.67 MiB |
| Embedded instruction | `glp1-cancer-normalization-haoran-20261018-bundle-instruction.md` |
| Instruction SHA-256 | `f7ca3478e9009942f376a423f4f65b16edb29111e5a20557430eedb6691b97a7` |
| Bundle SHA-256 | `fc856534775df1f43a7509fed2dc327d1089c1cb33de0ec88d77ed7ce9b34d56` |
| Aggregate payload SHA-256 | `b98d6b746743b426088da6f2001d0be390670fc427cb6fd4d4886e3d516eab2a` |

This bundle preserves the complete recoverable project state from the post-screening study set through Normalization v8. It includes study records, identity-validated full text, claims, the claim hierarchy, evidence anchors, normalization outputs, run-level audit records, the completion report, and the state information required for recovery. The exporter also generated a manifest-validated instruction file inside the archive with the scope, stage, owner, date, continuation point, Completion Gate, key counts, integrity identifiers, import commands, and access notice.

Operational instructions for both supported entry points are available in
[`checkpoint-transfer-user-guide.md`](checkpoint-transfer-user-guide.md).

## 2. Current progress

**371 deduplicated records → 109 screening inclusions → 56 studies with usable full text → 1,663 claim estimates → 8,221 valid evidence spans → 1,509 protocol-specific claims → 1,075 claims that currently meet the synthesis-ready criteria.**

Normalization is technically complete. The Completion Gate records 434 protocol-specific claims that still require action: 9 lack a required PICO code, and 425 require semantic proposal adjudication. Once these items have been addressed and the Completion Gate passes, the project can proceed to Canonicalization.

## 3. End-to-end data funnel

The bundle itself begins with the 109 studies accepted after screening. The change from 371 records to 109 accepted studies comes from the upstream screening history.

| Stage | Input | Output | Change and interpretation |
|---|---:|---:|---|
| Screening | 371 studies | 109 accepted studies | 262 rejected; 109 accepted |
| Full-text gate | 109 studies | 56 usable full texts | 53 studies retain a disposition indicating that usable full text was not obtained |
| Claim extraction | 56 studies | 1,296 claim families | One study can produce multiple findings |
| Claim hierarchy | 1,296 families | 1,625 estimands | Expanded by population, outcome, contrast, subgroup, time point, and analysis |
| Estimate expansion | 1,625 estimands | 1,663 claim estimates | One estimand can contain multiple specific estimates |
| Verification | 1,663 claims | 1,663 retained claims | 1,503 verified; 27 mismatch; 133 unsupported; 0 technical failure |
| Evidence anchoring | 1,663 claims | 8,221 evidence spans | 8,221 valid; 0 invalid |
| Claim relevance | 1,663 claims | 1,509 protocol-specific claims | 143 out of scope; 11 uncertain |
| Normalization source ledger | 18,301 source-field slots | 17,345 attempted fields | 908 missing; 48 not applicable |
| Normalization output | 17,345 attempted fields | 12,559 matched; 4,781 provisional; 5 explicitly unmapped | Invalid, unreachable, pending, and persistence failure were all 0 |
| PICO coverage | 1,663 claims | 1,662 claims with at least one PICO code | 1,618 claims had all four core PICO dimensions coded; 6,598 coded facets in total |
| Completion Gate | 1,509 protocol-specific claims | 1,075 ready; 434 not ready | 9 lacked a required PICO code; 425 awaited semantic adjudication |

A decrease in count represents the result of a stage gate. An increase represents the expansion of study content into claims, estimands, evidence spans, or field-value instances. The unit of analysis therefore changes across rows.

## 4. Screening and full-text gate

Upstream screening processed 371 deduplicated study records:

- Accepted: 109
- Rejected: 262

The 109 accepted studies formed the fixed Extraction input for this paired regression run. Fifty-six studies passed the full-text identity, access, and use-condition checks, representing 51.4% of the accepted studies. The remaining 53 studies remain in the bundle as study records:

| Full-text disposition | Studies |
|---|---:|
| Closed access | 28 |
| License ambiguous | 10 |
| Invalid full text | 7 |
| Open-access landing page only | 6 |
| Access denied | 2 |
| **Total** | **53** |

These 53 studies produced no extraction claims. All 56 studies with extraction output used extraction schema version 4.

## 5. Claim extraction, hierarchy, and verification

The 56 usable full texts produced:

- 1,296 claim families;
- 1,625 estimands; and
- 1,663 contrast-specific claim estimates.

Each usable full text produced an average of approximately 23.1 claim families, 29.0 estimands, and 29.7 claim estimates. Distinct outcomes, intervention–comparator contrasts, subgroups, time points, and analyses form separate structured claim instances.

Verification dispositions were:

| Disposition | Claims |
|---|---:|
| Verified | 1,503 |
| Mismatch | 27 |
| Unsupported | 133 |
| Technical failure | 0 |
| **Total** | **1,663** |

The store retains every claim and its disposition for audit and subsequent human review.

## 6. Evidence anchoring

The 1,663 claims link to 8,221 evidence spans, with an average of approximately 4.94 spans per claim. The current results are:

- Valid evidence spans: 8,221
- Invalid evidence spans: 0

Evidence spans that previously lacked precise source anchors were processed through deterministic repair, targeted repair, and renewed validation.

## 7. Claim relevance

Claim-level relevance dispositions were:

| Relevance disposition | Claims |
|---|---:|
| Protocol-specific | 1,509 |
| Out of scope | 143 |
| Uncertain | 11 |
| **Total** | **1,663** |

The 1,509 protocol-specific claims form the candidate set for formal synthesis and account for 90.7% of all claims. The bundle retains the remaining 154 claims for audit, human review, and other research questions.

## 8. Normalization

The six normalization dimensions produced 18,301 source-field slots:

- 17,345 populated fields entered normalization;
- 908 fields were missing; and
- 48 fields were not applicable.

Final dispositions for the 17,345 attempted fields were:

| Normalization disposition | Fields | Percentage |
|---|---:|---:|
| Matched | 12,559 | 72.4% |
| Provisional | 4,781 | 27.6% |
| Explicitly unmapped | 5 | 0.03% |
| Invalid | 0 | 0% |
| Unreachable | 0 | 0% |
| Pending | 0 | 0% |
| Persistence failure | 0 | 0% |

The 4,781 provisional field references include 4,654 proposed references and 127 quarantined proposal references.

### Paired run with BioPortal

The BioPortal-enabled paired experiment completed 2,528 reachable lookups:

- Grounded to an existing local vocabulary concept: 221
- No match: 46
- Ontology concept found without an acceptable local-vocabulary overlap: 2,261
- Unreachable: 0

The 46 no-match results and 2,261 no-overlap results produced 2,307 LLM fallback paths. The BioPortal experiment increased matched normalized fields from 12,315 to 12,559 and reduced the number of protocol-specific claims requiring semantic adjudication from 570 to 425.

## 9. PICO coverage and Completion Gate

Among the 1,663 claims:

- 1,662 received at least one PICO code, representing 99.94%;
- 1,618 had complete population, intervention, comparator, and outcome coding, representing 97.3%; and
- 6,598 coded PICO facets were retained.

PICO coverage uses the four core dimensions. The Normalization ledger also includes data source and confounder fields, so the two sets of statistics use different denominators.

Synthesis readiness among the 1,509 protocol-specific claims was:

| Completion status | Claims |
|---|---:|
| Ready | 1,075 |
| Missing a required PICO code | 9 |
| Semantic proposal adjudication required | 425 |
| **Total** | **1,509** |

The current Completion Gate status is `blocked`, and the recommended resume stage is `Normalize`. After the 434 pending claims have been addressed, the Completion Gate should be rerun. A passing result enables Canonicalization.

## 10. Expected state after import

A validated bundle import will:

1. Write the payload to a new store;
2. Update `state.store_path` to the target store;
3. Create local checkpoint `normalize/v1` in the new store;
4. Set `normalize/v1` as the active checkpoint;
5. Record the source bundle, source checkpoint, checksums, validation results, and continuation decision; and
6. Display the existing studies, claims, Normalization status, and `Normalize` as the next stage in the Interface.

Formal acceptance compared 7,381 immutable payload files, excluding the regenerated `state.json`, totaling 469,393,055 bytes. Missing files: 0. SHA-256 mismatches: 0.

### Reviewing this imported checkpoint in the updated Interface

> **Shuyan UI update · 2026-10-21:** the workflow below describes the modified
> Interface. The original bundle and its embedded instruction remain unchanged.
> See [the change log and user walkthrough](shuyan-ui-updates-and-user-guide-20261021.md)
> for the Haoran/Shuyan comparison and exact save/export boundaries.

The initial imported data has **1,663 claims**, of which **1,083 carry the system
`needs_review` flag** and **580 do not**. This is a claim-level flag count, not a
count of missing human verdicts or provisional vocabulary codes. Review reasons
can overlap and include terminology, extraction/verification, identity, and
content issues. These counts are also distinct from the Completion Gate's
9 missing-code claims and 425 claims requiring semantic adjudication.

The updated Review workspace defaults to **Needs review** and shows the 1,083
flagged claims across **55 studies**. **All claims** shows all 1,663 claims across
**56 studies**. One study with claims has no system-flagged claims. The project
still contains **109 accepted studies**; the other 53 have no extracted claims
and are absent from the claim-review selector. Filter counts do not indicate
that studies or claims have been deleted.

Review each claim's displayed reasons, compare the extracted fields with the
Markdown-formatted source panel, and record a verdict. Orange provisional-code
controls are visible because this checkpoint already contains Normalization
outputs; they support a separate shared-vocabulary decision. Browser verdict
counts track local drafts and do not automatically represent saved project
reviews or synthesis readiness.

For filter definitions, decision/export/import steps, vocabulary-edit boundaries,
and regeneration instructions, see [Review the imported evidence in the user
guide](checkpoint-transfer-user-guide.md#24-review-the-imported-evidence).

## 11. Use and sharing

- This bundle is a recoverable data checkpoint supported by both the CLI and Interface import workflows.
- The bundle contains article full text or full-text-derived files. Store and share it through locations that comply with the applicable article licenses and project access policy.
- Treat the `.lecp.zip` file as an immutable artifact and verify its SHA-256 checksum before import.
- Use a new target store for import to preserve both the source bundle and existing stores.
- The current recovery objective is to complete the remaining Normalization adjudications and rerun the Completion Gate.


### Shuyan interface continuation guide (2026-10-21)

The updated 8019 interface adds saved-result browsers for **Organize evidence by research question** (B) and **Compare evidence across studies** (C), alongside the Review and Normalize improvements. For current operations, count definitions, override warnings, exports, and the complete change record, use the [Shuyan UI updates and user guide](shuyan-ui-updates-and-user-guide-20261021.md) and [Checkpoint Transfer User Guide, sections 2.4–2.7](checkpoint-transfer-user-guide.md#24-review-claims-and-manage-terminology). This annotation does not change the source bundle's recorded results or its original instruction file.
