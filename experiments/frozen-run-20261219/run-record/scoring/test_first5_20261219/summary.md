# First look at the test set: five papers (2026-12-19)

- **Papers:** W2-09, W2-12, W2-13, W2-15, W2-20, drawn at random as set out in the scoring plan (section 8).
- **Unblinded:** 2026-12-20T05:54Z (UTC), after the label step.
- **Plan:** `scoring_plan_test_set_20261219.md`, sha256 b1954c7c…
- **Reference readers:** W2-09 Tien-Yu (reviewed), W2-12/13/15 Jiale (reviewed), W2-20 Mengshan.
- **Claims scored:** the frozen run's verified claims. All 183 numeric claims of these papers are verified, so the scores before verification are the same.

## Recall: how much of the human extraction the pipeline found (strict; lenient is the same)

| | Frozen run (12/19) | Earlier run (10/27) |
|---|---|---|
| S1-D1: all estimates, all gold | 108/335 = 32% | 38/335 = 11% |
| S1-D2: all estimates, numbers in the text read | 108/109 = 99% | 38/109 = 35% |
| S2-D1: main analyses, all gold | 66/68 = 97% | 37/68 = 54% |
| S2-D2: main analyses, numbers in the text read | 66/67 = 99% | 37/67 = 55% |

- **Why S1-D1 is low:** W2-09 has 245 gold estimates, and 225 of them are in its supplement (Supplementary Table 6 alone holds 170 subgroup risk differences). Supplements are not read, by design. Without W2-09, S1-D1 is 89/90 for the frozen run and 23/90 for the earlier run.
- **D2 per paper, frozen run (earlier run):** W2-09 19/20 (15/20), W2-12 4/4 (1/4), W2-13 12/12 (12/12), W2-15 36/36 (9/36), W2-20 37/37 (1/37).

## Precision and repeats (gold-only, a lower bound)

- **All estimates:** 108 of 183 claims matched = 59% (earlier run 38 of 101 = 38%).
- **The 75 unmatched claims:**
  - 34 are repeats of a matched estimate (19% repeat rate);
  - 13 are W2-09 main-text results that share a point estimate with a supplement row but have a different interval, so the pairing is by chance;
  - 10 have the point estimate without an interval;
  - 8 are non-comparative (7 in W2-13);
  - 10 are not in gold.
- **Main analyses** (claims the label step calls main): 27 of 69 = 39%.
- **Not yet reviewed by a person.**

## Analysis type: label step against the reader, on 108 matched estimates

- **Overall:** same type for 67 of 108 (62%). Reader subgroup → label subgroup 35/35; reader sensitivity → label sensitivity 7/7.
- **Reader main → label main** only 25 of 66. The label gave:
  - "unclear" 21 times, including the paper's declared primary analysis: W2-09 per-protocol (13) and W2-15 intention-to-treat (8);
  - sensitivity 15 times: W2-15 time-on-drug analyses, which the reader calls secondary, and W2-13 negative-control outcomes, which the reader calls main;
  - subgroup 5 times.
- **What this means:** part of the gap is definition (secondary and negative-control analyses count as main under the gold rule) and part is real label error ("unclear" on primary analyses). Under plan section 10, a revised label may be scored beside these figures as revised after testing.

## Labels on the 108 matched pairs (model-rated, same or compatible)

| Field | Same or compatible |
|---|---|
| Population | 100% |
| Intervention | 98% |
| Comparator | 99% |
| Outcome | 100% |
| Subgroup | 86% |
| Time window | 70% |

- **Time window:** the pipeline left it blank for all 32 W2-15 pairs.
- **Subgroup:** most of the "different" ratings are an analysis set (per-protocol, sustained exposure) rated against an empty gold subgroup cell.
- **Possible real errors to check:** W2-15 comparator (pipeline includes exenatide, gold excludes it) and W2-12 intervention (pipeline lists insulin degludec/liraglutide).
- **Review file:** `new_field_agreement/field_agreement_to_review.csv`.
- **Cost:** field agreement $0.19; label step for the whole store $4.47.
