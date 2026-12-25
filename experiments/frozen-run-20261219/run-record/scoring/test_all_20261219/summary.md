# Test set, all 20 papers: data extraction (2026-12-19)

- **Plan:** `scoring_plan_test_set_20261219.md` (sha256 b1954c7c…), unchanged since before unblinding.
- **Unblinded:** first five 2026-12-20T05:54Z, all 20 at 06:04Z (UTC).
- **Claims scored:** the frozen run's verified claims (commit a6cc730). Scores before verification are the same: no gold estimate was found only by a claim that verification then rejected.
- **Earlier pipeline:** the 1,415 curated claims of the 27 October run.
- **First look:** `results/test_first5_20261219/summary.md`.
- **Human review:** not done yet (size to be decided).

## Week 2: 15 papers, one reference reader each (pooled figures)

### Recall, strict (lenient is the same within 0.5 points)

| | Frozen run | 95% CI (Wilson) | Paper bootstrap* | Earlier run (10/27) |
|---|---|---|---|---|
| S1-D1: all estimates, all gold | 359/768 = 46.7% | 43–50% | 21–90% | 168/768 = 21.9% |
| S1-D2: all estimates, numbers in the text read | 359/404 = 88.9% | 85–92% | 72–99% | 168/404 = 41.6% |
| S2-D1: main analyses, all gold | 203/253 = 80.2% | 75–85% | 60–96% | 126/253 = 49.8% |
| S2-D2: main analyses, numbers in the text read | 203/232 = 87.5% | 83–91% | 67–99% | 126/232 = 54.3% |

\* The paper bootstrap resamples papers (4,000 draws). It was added after unblinding as a descriptive figure: 73 of the first five's 109 in-text estimates came from two papers, so the papers are not independent observations.

- **Per paper:** median recall is 100% (S1-D2), with 11 of 15 papers at or above 95%.
- **Lowest papers:**
  - W2-08: 12/36 found (earlier run 22/36);
  - W2-11: 47/62 (earlier run 40/62);
  - W2-01: 10/12.
- **S1-D1 is low because of supplements.** 364 of the 768 gold estimates have numbers that are not in the text the pipeline read, almost all from supplements, which are left out by design. W2-09 has 225 of these (one supplementary table of 170 subgroup estimates) and W2-04 118.

### Recall per paper (plan section 13, added after unblinding)

Supplements are left out. The full list is in `paper_level_recall.csv`.

| | Recall ≥80% | ≥90% | 100% |
|---|---|---|---|
| Frozen run, all estimates (S1-D2, 15 papers) | 13 | 12 | 9 |
| Frozen run, main analyses (S2-D2, 14 papers) | 12 | 12 | 10 |
| Earlier run, all estimates (S1-D2) | 7 | 6 | 5 |
| Earlier run, main analyses (S2-D2) | 6 | 6 | 6 |

- **Below 80% in the frozen run:**
  - S1-D2: W2-08 (12/36) and W2-11 (47/62);
  - S2-D2: W2-08 (10/32) and W2-01 (6/8).
- **Small papers:** three have 4 or fewer estimates (W2-12 4, W2-14 1, W2-17 1), so their 100% says little.

### The 45 in-text estimates not found

- **W2-08 (24).** Table 3 prints every hazard ratio twice, uncalibrated and calibrated, for unadjusted, PS-matched and PS-stratified models. Gold has both columns (36 estimates). The pipeline took mostly one of the two and none of the unadjusted rows. The earlier run happened to take the other column more often.
- **W2-11 (15).** In the chunk that holds the results section, extractor A (Haiku) failed and the pipeline kept extractor B's (Gemini's) drafts alone. Three chunks in the whole run went this way: W2-11, dev paper W2-19 and one paper without gold (pmid 40471238). In each, Haiku's reply reached the output limit (finish_reason "length", at about 200,000 characters) on both of the extractor's two attempts. These chunks print dozens of estimates, and the full claim JSON for all of them does not fit in one reply.

**Rerun (plan section 13).** The three chunks were sent again with the same code on a copy of the store, for $5.55, most of it on verifying the three studies' claims again. Haiku hit the limit again in all three, so W2-11 has the same 90 verified claims and the scores do not change (`rerun_failed_chunks_verified/`). A fix needs a pipeline change, such as splitting a chunk when the reply hits the limit, and belongs to the next version. Gemini skipped the stratified-analysis paragraph (11 subgroup HRs) and some site-specific HRs in prose. The earlier run found 14 of these 15.
- **Others (6):** W2-01 2 (numbers matched under another measure name), W2-10 2, W2-04 1, W2-09 1 (no interval).

### Precision (gold-only, a lower bound) and repeats

- **Frozen run:** 359 of 587 numeric claims match a gold estimate = 61%. 94 are repeats of a matched estimate (16%), and 134 are unmatched and not a repeat; these need human review.
- **Earlier run:** 168 of 325 = 52%, with 14% repeats.
- **Main analyses (claims the label step calls main):** 107 of 209 = 51%.

### Analysis type: label step against the reader, on the 359 matched estimates

- **Overall:** same type for 239 (67%).
- **By the reader's type:**
  - reader subgroup → label subgroup 122/135 (90%);
  - reader sensitivity → label sensitivity 15/21;
  - reader main → label main 102/203 (50%), with "unclear" 78, sensitivity 16 and subgroup 7.
- **The label step's main weakness is "unclear" on main analyses.** Recall itself does not depend on labels; only the label-dependent figures do (plan section 10).

### Labels on the 359 matched pairs (model-rated, same or compatible)

| Field | Same or compatible |
|---|---|
| Population | 100% |
| Intervention | 99% |
| Comparator | 100% |
| Outcome | 99% |
| Subgroup | 95% |
| Time window | 86% |

- **Time window:** the pipeline left it blank for 51 pairs (W2-15 32, W2-01 6, W2-08 6, W2-10 4, W2-11 2, W2-17 1).
- **Pairs with no field different or missing:** 293 of 359 (82%).
- **Review file:** `new_field_agreement/field_agreement_to_review.csv` (66 problem pairs + 30 sampled).

## Week 1: five papers, four readers; the pipeline as a fifth reader

Each reader in turn is the reference. The pipeline's recall against that reader is set beside the other three readers' recall against the same reader. Figures are pooled over the readers and papers (`w1_fifth_reader/`).

| Cell | Pipeline | Other readers |
|---|---|---|
| S1-D1 | 250/388 = 64% | 747/1164 = 64% |
| S1-D2 | 250/332 = 75% | 675/996 = 68% |
| S2-D1 | 110/184 = 60% | 434/552 = 79% |
| S2-D2 | 110/151 = 73% | 388/453 = 86% |

- **Per paper (S2-D2, pipeline vs readers):** W1-01 100% vs 100%, W1-02 100% vs 100%, W1-03 100% vs 100%, W1-04 100% vs 83%, W1-05 57% vs 83%.
- **W1-05 explains the gap.** Its main results table prints a risk ratio and a hazard ratio for every outcome. The pipeline took the hazard ratios (14 drafts from that table), and readers who recorded the risk ratios count those as missed. This is the same pattern as W2-08: when a row prints two estimates for one result, the pipeline keeps one.

### Week 1: the other secondary measures

These use the same rules as Week 2. Per-paper figures follow plan section 13 (added after unblinding).

- **Recall per paper and reader:** share of (paper, reference reader) combinations reaching 80% recall.

  | | Pipeline (20 combinations) | Readers against readers (60) |
  |---|---|---|
  | All estimates (S1-D2) | 14 (70%) | 40 (67%) |
  | Main analyses (S2-D2) | 17 (85%) | 54 (90%) |

  - For main analyses the pipeline reaches 100% against every reader in W1-01 to W1-04.
  - W1-05 reaches 80% against 1 of 4 readers (the RR + HR rows).
- **Labels on the 250 pipeline–reader matched pairs** (same or compatible):

  | Field | Same or compatible |
  |---|---|
  | Population | 100% |
  | Intervention | 100% |
  | Comparator | 95% |
  | Outcome | 100% |
  | Subgroup | 99% |
  | Time window | 92% |

  The field ratings for all readers cost $0.48, with the Week 2 answers taken from cache.
- **Gold-only precision depends on the reader:** Grace 31%, Tien-Yu 38%, Mengshan 48%, Jiale 66% of the pipeline's 137 numeric claims. The readers annotate different shares of each paper, which is why precision needs a human review.

## Verification step on the test papers

- **All 20 test papers:** 724 of 742 claims verified (97.6%); 12 mismatch and 6 unsupported.
- **Correct claims were kept.** 460 claims match a gold estimate exactly, and 459 of them were verified. The one rejected (W2-10) has a verified twin with the same numbers, so no gold estimate was lost to verification.
- **The 18 rejected claims:** 16 match no gold estimate, and 13 of them are in W2-08. There the extractor wrote numbers that the paper does not print (checked by hand on 12/19 during the run).

## Costs of this step

- Label step (all 3,565 claims): $4.47.
- Field agreement: $0.19 (first five) + $0.55 (all 15).
- Matching and scoring: free.
