# Test-set scoring plan: data extraction

Written and locked on 2026-12-19, before any test-set gold sheet was compared with the frozen run's output. The SHA-256 of this file is kept in `test_lock_record_20261219.json` and in `gold_sets.json` (`scoring_plan`).

After unblinding, the rules in sections 1–7 do not change. Section 8 names the one decision left open.

Amended once on 2026-12-19, still before unblinding: section 12 and the "Labels" point of section 10 were added. Both hashes are in the lock record.

## 1. What is scored

- **Pipeline output:** the frozen extraction run. Code commit `a6cc730` (local tag `frozen-extraction-20261219`; on GitHub as branch `mengshan/extraction-next-20261127`). Store `~/living-evidence-work/frozen-run-20261218/store`; hashes of its `claims/` and `studies/` are in the lock record.
- **Label step:** run once on this store before unblinding, with the configured models (gpt-6-luna and claude-haiku-5.5 as reviewers, gpt-6.1-terra as judge). The label code has not changed since 2026-12-02, so it is the same code used on the dev papers on 2026-12-18.
- **Test set:** the 20 papers fixed on 2026-12-09: Week 1 #01–#05 and Week 2 #01, #04, #06–#15, #17, #18, #20. The dev papers (Week 2 #02, #03, #05, #16, #19) are in no test figure.
- **Gold:** the readers' annotation sheets listed in `gold_sets.json`, used as they are. File hashes are in the lock record.

## 2. Reference readers

- **Week 2:** one reference sheet per paper.
  - W2-01: Grace (reviewed), the same reader as W2 #02–#05.
  - W2-15: Jiale (reviewed by Tien-Yu). Mengshan's sheet is not used as the reference, because she built the pipeline.
  - All other Week 2 papers: their only sheet.
- **Week 1:** four independent readers and no consensus sheet, so these papers are not in the pooled figures. They are reported as "AI as a fifth reader": the AI's recall against each reader, beside each reader's recall against each of the other three. Both use the same matcher and rules. The reader-against-reader comparison is to be built before Week 1 is scored.
- **Pooled figures:** the 15 Week 2 test papers.

## 3. Unit and match

- **Unit:** one effect estimate in a gold sheet: the measure, the point estimate and the confidence interval as printed.
- **Pipeline claims scored:** claims whose verification status is "verified", which are the ones a user sees. As a secondary figure, all claims before verification.
- **Strict match (primary):** same measure family, same point estimate and same two interval bounds as printed. The assignment is one to one (`gold_match_strict.py`), and the PICO labels only break ties.
- **Lenient match (secondary):** a strict match, or the same numbers under another measure name, or the same estimate printed with a different number of decimals.

## 4. Recall (primary): how much of the human extraction the pipeline found

Recall = gold estimates matched to a verified claim ÷ gold estimates in scope.

- **Scope S1:** all estimates.
- **Scope S2:** main analyses only. The reader's analysis role is neither subgroup nor sensitivity, and the subgroup cell is empty, as in the codebook. An estimate for one agent within the drug class (for example semaglutide alone, when the study's exposure is GLP-1RA) is a subgroup, as in the codebook.
- **Denominator D1:** all gold estimates in scope.
- **Denominator D2:** the gold estimates in scope whose numbers are printed in the text the pipeline read. That text is the main text plus the figure and table readings; supplements are left out by design.
- A gold estimate counts as found when its numbers are matched, whatever analysis type the pipeline gave it.
- **Reported:** S1-D1, S1-D2, S2-D1 and S2-D2, pooled over the 15 papers and for each paper, as strict matches with lenient matches beside them.

## 5. Analysis type (secondary)

- On matched pairs, the label step's analysis type (main, subgroup or sensitivity) is compared with the reader's role. Single-agent estimates follow the codebook (subgroup). The result is reported as percent agreement for each reader category.
- Also reported: main-analysis recall that requires the pipeline to have labelled the claim "main" (`main_only_score.py`).

## 6. Precision (secondary): how much of what the pipeline extracted is right

- **Claims in scope:**
  - S1: all verified claims of the paper.
  - S2: verified claims that the label step calls main and does not limit to a subgroup.
- **Gold-only precision** = matched claims ÷ claims in scope. This is a lower bound, because readers do not annotate every estimate in table-heavy papers.
- **Reviewed precision** = (matched claims + unmatched claims judged correct) ÷ claims in scope. Unmatched claims are judged on a random sample, and the sample's correct share is applied to all unmatched claims of the scope.
- **A claim is correct when** its numbers are printed in the paper for that result, and its population, intervention, comparator, outcome, subgroup and time window describe that result. For S2 it must also be a main analysis under the codebook.
- **Repeats:** the same estimate extracted again from another place in the paper counts as correct, and is also counted in a separate repeat rate.

## 7. Labels on matched pairs (secondary)

`field_agreement.py` rates population, intervention, comparator, outcome, subgroup and time window on every matched pair, reported as same-or-compatible against different. These are model ratings; a sample is checked by a person.

## 8. First look, and the one decision left open

- **First look:** five of the 15 Week 2 test papers are drawn at random and scored first. The draw sorts the 15 paper ids and takes Python `random.Random(20261219).sample(ids, 5)`; it is recorded in the lock record. These five stay in the test set, and the final figures use all 15.
- **The only decision allowed after the first look:** whether to add human review, and how much. That means the size of the random sample of unmatched claims (section 6), and whether disagreements are adjudicated (section 9).
- **What does not change:** sections 2–7 stay as written, and the pipeline is not changed or rerun for the test papers.

## 9. Adjudicated reference (secondary; only if human review is added)

- **Who reviews:** someone who is not the paper's reference reader and, where possible, not Mengshan.
- **What they look at:** the disagreements, that is the gold estimates missed, the number conflicts and the sampled unmatched claims. They see the two versions as A and B and are not told which one came from the pipeline.
- **Corrections to gold:** a sheet is corrected only where the paper's printed text shows it is wrong, for example a mistyped digit. Every correction is listed.
- **Primary figures** always use the sheets as they are.

## 10. After unblinding

- **No reruns for the headline figures:** no pipeline change is rerun on the test papers. A problem found in testing is fixed in a later version and reported as found after testing.
- **Labels:** the figures that depend on the label step (sections 5 and 6, S2) are reported from the frozen labels. A revised label prompt or rule may be run afterwards and scored with the same, unchanged scoring code; its figures are reported beside the frozen ones as revised after testing. Labels are never edited by hand.
- **Known limitation:** 11 of the 20 test papers were in an error analysis of an earlier pipeline version on 2026-11-18, before the dev/test split of 2026-12-09: Week 1 #01–#05 and Week 2 #01, #04, #15, #17, #18, #20.
  - The changes that followed were general: tables outside the article body, extraction of all outcomes, and figure reading.
  - Since the split, no test-set gold has been compared with pipeline output. During the frozen run, pipeline output on some test papers was read against the paper text, never against gold.

## 11. Outputs

- First look: `extraction-qa/results/test_first5_20261219/`.
- Full test set: `extraction-qa/results/test_all_<date>/`.

## 12. Comparison with the earlier pipeline (secondary)

- **Earlier output:** the run of 27 October 2026 (the team's 109-study regression set). Its curation step passed on 1,415 claims, kept in `~/living-evidence-work/dev-run-20261208/store/curated_claims` (curation run 2026-10-27). These are the claims that version passed on to users and to synthesis, so they stand beside the verified claims of the frozen run.
- **Scored the same way:** the same matcher, rules, reference readers and papers as sections 2–4. Recall is computed for S1 and S2 under D1 and D2, and gold-only precision as in section 6.
- **D2 for both versions** uses the text the frozen run read, so both are scored on the same gold estimates. The earlier version read less of each paper (no figure reading, and tables outside the article body were lost), and that is part of what is compared.
- **Reported:** the difference in recall between the two versions on the same papers, pooled and for each paper.
- **Grouping is not compared here.** It is evaluated separately, once the coding and synthesis steps have run on the frozen store.

## 13. Added after unblinding (secondary, descriptive)

Amendment 2, made on 2026-12-19 after all 20 papers had been unblinded. Sections 1–12 are unchanged. Everything below uses their definitions and is reported as added after the results were seen.

- **Recall per paper.** For each Week 2 paper and its reference reader, recall under S1-D2 and S2-D2 (supplements out). Reported:
  - the full list, with each paper's number of estimates;
  - how many papers reach 80%, 90% and 100%.

  Several cut-offs and the full list are shown because the cut-off was chosen after the results were seen. A paper with no estimate in a cell is left out of that cell. Script: `paper_level_recall.py`.
- **The same for Week 1**, for each (paper, reference reader) combination, for the pipeline and for the readers against each other.
- **Paper bootstrap interval** for pooled recall (4,000 draws of papers).
- **Rerun of three failed chunks.** In three chunks of the run, extractor A's reply (Haiku) ran to about 200,000 characters and was cut off, so only extractor B's drafts were kept. These three chunks are sent again with the same code and configuration, on a copy of the store. The three are W2-11, dev paper W2-19 and one paper without gold. They were chosen by the pipeline's own record of the failed call, not by score. The result is reported beside the as-run figures, which stay the primary ones (section 10).
