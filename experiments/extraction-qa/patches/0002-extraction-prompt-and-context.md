# Proposed change to the extraction step (pilot-tested 2026-11-18)

Target: `src/living_evidence/agent/openrouter_extractor.py` on `extract-review-unified-workspace-20261027`
(prompt `claim-extraction-v5-effect-measures`). Not applied to any repository yet.

## Why

Each chunk is extracted on its own, with only Scope and Title as context. A Results chunk that
says "compared with the control group" cannot know what the control group received, so labels come
out as "Control group (non-users)". The extractor also skips many results that are not about cancer
and many table rows.

## What changes

1. **One extra call per paper: a study context card.** Input: title + abstract + methods
   (text before the Results heading, capped at 18,000 characters). Output: population, exposure
   groups, comparator groups, outcomes (with composite components), design, data source, follow-up.
2. **The card is added to every chunk's user message**, before `Source chunk:`:

   ```
   STUDY CONTEXT (from this paper's abstract and methods; use it to write complete labels,
   do not extract claims from it):
   {card JSON}
   ```
3. **Rules appended to the system prompt** (after `_BASE_TAIL`): see below.
4. **Text rendering includes tables outside `<body>`**: see `0001-pmc-render-tables-outside-body.diff`.

## Rules appended to the system prompt

```
LABEL RULES. These rules decide how every "label" is written.
1. A label must be understandable on its own by a reader who has not seen the paper, and must name the actual concept.
2. intervention and comparator: name the drug, drug class or procedure the group received. For a group defined by NOT taking something, say what was not taken, e.g. "No GLP-1 RA use (propensity-matched non-users)". Never write only "control group", "controls", "comparator", "comparison group", "non-users", "reference group", "matched cohort", "unexposed" or "usual care" without saying what that group did or did not receive.
3. population: name the disease or condition that defines the cohort, e.g. "Adults with type 2 diabetes" or "Adults with obesity without diabetes". A drug that people started, or a database name, is not a population.
4. outcome: name the event. For a composite outcome, list its components in parentheses, e.g. "Major adverse liver outcomes (decompensated cirrhosis, hepatocellular carcinoma, liver transplantation, liver-related death)".
5. When the passage uses shorthand such as "the control group", "the comparator cohort", "users vs non-users" or "the primary outcome", take the full definition from the STUDY CONTEXT block, which comes from this paper's own abstract and methods. If neither the passage nor the STUDY CONTEXT says what a group received, keep the paper's wording and add "(not defined)".
6. Keep subgroup, time window and analysis type out of the four labels: put the subgroup or analysis set in "analysis_population" and the time window in "time_frame". Word the same concept identically across all claims of this paper.
7. Each label's "quote" is still a verbatim span of the Paper text. If the passage only has shorthand, quote the shorthand and write the full meaning in the label.
8. Extract claims only from the Paper text block, never from the STUDY CONTEXT block. Do not create one claim per outcome or group listed in STUDY CONTEXT: emit a claim only when the Paper text itself reports a result for it (a number, or an explicit statement of the finding), and never emit a claim whose finding has no quote.

COMPLETENESS RULES.
9. Report every effect estimate that the Paper text gives with a confidence interval or p-value: primary, secondary, safety, subgroup and sensitivity results, in prose and in tables, also when the outcome is not cancer. Mark relevance in "claim_relevance" instead of leaving results out.
10. When one sentence or one table row lists several estimates (several outcomes, cohorts or comparators), emit one claim for each estimate.
11. Copy numbers exactly as printed, with all their decimals. When the text and a table give different numbers for the same result, emit the table's numbers and quote the table row.
```

## Study card prompt (system)

```
You read the title, abstract and methods of one observational study and summarize who was compared with whom, so that results reported later in shorthand ("the control group", "non-users") can be understood. Copy the paper's own definitions; do not infer. If a group is defined by not receiving a drug, say which drug or drug class. Use null when the text does not say.

Return only JSON:
{"population": "<who was studied: the defining disease or condition and key inclusion criteria, one sentence>",
 "exposure_groups": [{"name": "<as the paper calls the group>", "definition": "<drug(s) or class, and how exposure was defined>"}],
 "comparator_groups": [{"name": "<as the paper calls the group>", "definition": "<what the group received or did not receive>"}],
 "outcomes": [{"name": "...", "definition": "<definition; for a composite, its components>", "primary": true|false}],
 "design": "<e.g. retrospective cohort, 1:1 propensity score matching, active-comparator new-user design>",
 "data_source": "...", "follow_up": "...", "subgroups": ["..."]}
```

## Pilot result (3 gold papers, extractors only, both models pooled)

| Paper | Gold claims | Same numbers, current | Same numbers, new | Vague comparator labels, current | new |
|---|---|---|---|---|---|
| Week 2 #19 (PMID 39796706) | 70 | 28 (40%) | 49 (70%) | 35 of 47 | 0 of 150 |
| Week 2 #03 (PMID 41257737) | 29 | 17 (59%) | 21 (72%) | 0 of 35 | 0 of 45 |
| Week 2 #16 (PMID 42389160) | 23 | 4 (17%) | 12 (52%) | 1 of 5 | 0 of 17 |
| Total | 122 | 49 (40%) | 82 (67%) | | |

Extractor cost for the three papers: $0.76 current, $1.35 new.

## Things to settle before this goes into the pipeline

- **The verifier needs the same context.** A label such as "No GLP-1 RA use" is no longer a
  verbatim quote of the chunk, so `dual_verifier` should receive the study card too, or it may
  mark such labels unsupported. Not tested.
- **Output length.** Claude Haiku 4.5 writes about 1,000 to 1,500 output tokens per claim, Gemini
  3 Flash about 400 to 600. In the pilot Haiku reached a 32,000-token output limit on 5 of 22 calls
  (table-heavy chunks), in both variants. A large table cannot be extracted in one call with the
  current verbose claim object; options are smaller table chunks or a compact per-row format.
- **Scope.** Rule 9 asks for non-cancer results too, because the gold standard has them. If only
  cancer outcomes should count, drop that part of rule 9; cost goes down.
- **Wording still varies a little** ("No GLP-1 RA use" / "No GLP-1 receptor agonist use"); the
  normalizer maps these to the same concept.
