# Synthesis design for v1.0-beta

> **Step names changed on 2026-12-26.** Fidelity is now Abstract check (`abstract-check`), Code is
> Standardize terms (`standardize-terms`), Label is Classify estimates (`classify-estimates`) and
> Synthesize is Group by question (`group-by-question`). This document keeps the names it was
> approved with; the old commands still work.

Approved by the project owner on 2026-12-01, with three additions (marked **added**). Counts
are from the GLP-1 and cancer store (1,059 numeric findings). The implementation plan is
`docs/plans/2026-12-01-synthesis-implementation.md`.

## What it produces

For each question: the studies that address it, one estimate per study, all in the same
direction, side by side. No pooling.

## Pipeline

find → extract → fidelity → **code** → **label** → **synthesize** → dashboard. The old
`normalize`, `canonicalize` and `mismatch` commands leave the default path and `refresh`; the
distance tab is hidden.

## 1. Code (needs the vocabulary file)

The pilot's method, moved into the package: split each distinct label into its concept, retrieve
candidates from the Athena index (SNOMED CT, RxNorm, ATC), two models pick, a third settles
disagreements. Answers are cached per label; the dry run and budget apply; about $1 to $3 for
this store. The index stays outside git, at a path set in `config.json`. Output: one file per
claim in `standard_codes/`. The existing `code` and `code_status` fields are untouched.


## 2. Label (no vocabulary needed)

One pass over each numeric finding's extracted fields and quote, not the article. Two models
label, a third settles disagreements; approved to $10, expected under $1.

- Labels: analysis type (main, sensitivity, subgroup); adjustment level; whether the authors
  call it primary or main; and which group is the reference (see Direction).
- "Reported in the abstract" and position in the paper are read from stored text, no model.
- Output: one file per claim in `estimate_labels/`, with models, prompt version and
  `reviewed: false`. "Stored with the claims" means beside them, keyed by claim id:
  such files survive re-curation, checkpoints and bundles.

## 3. Questions

Population group × intervention class × comparator class × outcome group, through the
vocabulary hierarchy, never by validation status. The lists live in a per-project profile file;
one ships for diabetes drugs and cancer, and Step 5 adds one for fractures.

- **Population:** type 2 diabetes; obesity or overweight; prediabetes; mixed or other.
  Requiring type 2 diabetes makes a cohort type 2 diabetes whatever its weight criteria; diabetes of unstated type is mixed or other.
- **Drugs:** ATC level 4; insulins at A10A; tirzepatide its own class, plus a roll-up with
  GLP-1 RAs. A combination arm is its own class.
- **Non-drug comparators:** non-use; placebo or usual care; other; bariatric surgery
  listed separately.
- **Outcomes:** cancer site, "any cancer", or a named composite, each split into new cancer,
  cancer death, and outcomes after diagnosis; types are never grouped together.
  - After diagnosis, the site is the cohort's cancer, and death, recurrence or progression, and
    other outcomes are separate questions (about 90 findings, 7 studies). **Added:** all-cause
    death and cancer-specific death are separate questions when both appear.
  - A composite shows each study's own wording. The pilot's hand-written per-study notes ship
    in the cancer profile, marked as not clinically reviewed.
- **Outside the question** is decided by the coded outcome against the profile's scope
  (malignant neoplasms and the named composites), not by the stored relevance mark, which calls
  every finding in scope. About 170 non-cancer findings go there. Benign and precursor lesions
  (about 40) get their own bin.
- **Other bins:** within-class comparisons; negative controls; direction unknown; not coded.

## 4. One estimate per study and question

In order, with the deciding rule recorded and shown:

1. At the question's own level over a narrower one (class over single drug). **Added:** when
   a study has only single-drug estimates, the pick is marked "single-drug estimate".
2. Main over sensitivity and subgroup analyses.
3. Whole population over subgroups.
4. Fully adjusted over less adjusted.
5. Tie-breakers: called primary or main by the authors; reported in the abstract; first in the
   main results table, implemented as earliest in the paper because tables are not
   reliably marked in stored text.

Everything else is kept as secondary.

## 5. Direction and measures

- Every ratio is shown as index drug versus comparator (GLP-1 RA here, set per project);
  reversed ones are inverted with interval bounds swapped; unknown direction is flagged and
  left out. HR, RR, OR and IRR are shown separately.
- Direction is read from the finding's own wording: the stated comparison, and the reference
  group from the label pass. Arm order alone is never trusted, since some findings list the
  arms one way and report the ratio the other. If the two disagree or neither is clear, the
  direction is unknown. 218 of 932 ratio findings state no comparison. **Added:** when a
  finding states no comparison and its study has a single comparison, the direction is taken
  from the study's stated reference group and marked "from study design"; with several
  comparisons, or conflicting wording, it stays unknown.
- The primary estimate is chosen among ratios. Risk differences and other measures are listed
  under the question as "other measures", as reported. A study with only those, or with results
  in words only, is still listed and counted: "n studies, k with a ratio".

## 6. Dashboard

One synthesis view replaces comparisons and questions: questions with study counts; per
question one row per study (estimate, interval, data source, deciding rule); secondary
estimates on expand; switches for class or single drug, outcome group or specific outcome, one
comparator or any; the bins above.

## Build order

1. Label pass and primary-estimate rules (no file needed).
2. Direction, measures, grouping and dashboard, tested on a small synthetic vocabulary.
3. Coding step and the real GLP-1 run when the file arrives.

## Not in this release

Pooling, review screens, graded distance, web pages for the new stages, risk differences in
the comparison view.
