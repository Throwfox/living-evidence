# Synthesis implementation plan (v1.0-beta)

**Goal:** build the approved design in `docs/specs/2026-12-01-synthesis-design.md`: code, label
and synthesize steps after extraction, and a dashboard view that shows one estimate per study
and question.

**Spec:** `docs/specs/2026-12-01-synthesis-design.md`, plus the owner's three additions of
2026-12-01 recorded under "Approved additions" below. Read both before any task.

**How work lands:** every commit goes to `dev`. No other branches, no pull requests, nothing
merged into `main`. CI runs on each push to `dev`.

## Global constraints

- No model call on a real store without the owner's approval. Approved so far: the label pass
  (including the study-design direction pass) up to $10; the coding run on the GLP-1 store up to
  $5. Search, screening and extraction are never re-run on `stores/glp1-cancer`.
- Every model call goes through the metered transport (`metered_send`), so `--max-cost` and the
  project budget apply. Every paid command has a `--dry-run` that calls no model.
- Tests never use the network or a real vocabulary: model transports are injected, and
  vocabulary lookups run against `InMemoryVocabulary`.
- The Athena files and the index built from them never enter git. Their locations come from
  `config.json`, not from code.
- Existing claim fields (`code`, `code_status`) and the old `normalize`, `canonicalize` and
  `mismatch` commands are left working.
- Grouping never reads `code_status`.

## Approved additions (2026-12-01)

1. **Direction fallback.** When a ratio finding states no comparison and its study has a single
   comparison, take the direction from the study's stated reference group and mark it "from
   study design". Several comparisons, or conflicting wording, leave direction unknown. Report
   how many of the 218 findings with no stated comparison this recovers.
2. **Death after diagnosis.** All-cause death and cancer-specific death are separate questions
   when both appear.
3. **Single-drug pick.** When a study has only single-drug estimates for a class-level question,
   the pick is marked "single-drug estimate" in the dashboard.

## Layout

New package `src/living_evidence/tools/synthesis/`:

| File | Responsibility |
|---|---|
| `measures.py` | effect-measure family (HR, RR, OR, IRR, other) and ratio inversion |
| `labels.py` | `EstimateLabel`, `StudyDesignLabel`; read and write `estimate_labels/` |
| `label_run.py` | the label pass and its dry run |
| `direction.py` | decide and apply direction for one estimate |
| `primary.py` | ranking rules, tie-breakers, the deciding rule |
| `vocabulary.py` | `Vocabulary` protocol, `Concept`, `InMemoryVocabulary` |
| `athena.py` | build and open the Athena index (SQLite); candidate retrieval; release info |
| `codes.py` | `StandardCodes`; read and write `standard_codes/` |
| `code_run.py` | the coding step and its dry run |
| `profile.py` | grouping profile schema and loader |
| `profiles/diabetes-drugs-cancer.json` | the shipped profile |
| `grouping.py` | coded claim to question key and bin |
| `synthesize.py` | orchestration; writes `synthesis/synthesis.json`; ledger |

New agents in `src/living_evidence/agent/`: `json_chat.py` (cached JSON chat over the metered
transport, ported from the pilot's `llm_client.py`), `estimate_labeler.py`, `concept_coder.py`.

Store additions: `estimate_labels/<claim_id>.json`, `estimate_labels/_studies/<study_id>.json`,
`standard_codes/<claim_id>.json`, `synthesis/synthesis.json`, and answer caches under
`_audit/model-cache/`.

Config additions (all optional):

```json
"standard_vocab": {"athena_dir": "athena", "index_path": ".cache/athena-index.sqlite"},
"synthesis": {
  "profile": "diabetes-drugs-cancer",
  "label": {"model_a": "openai/gpt-6-luna", "model_b": "anthropic/claude-haiku-5.5",
            "judge_model": "openai/gpt-6.1-terra"},
  "code":  {"model_a": "openai/gpt-6-luna", "model_b": "anthropic/claude-haiku-5.5",
            "judge_model": "openai/gpt-6.1-terra"}
}
```

Relative paths are resolved against the directory of `config.json`.

## Data shapes

**EstimateLabel** (one per numeric claim):

```
claim_id, study_id
analysis_type:   main | sensitivity | subgroup | unclear
adjustment:      unadjusted | partly_adjusted | fully_adjusted | unclear
author_primary:  true | false | null        (authors call it primary or main)
orientation:     as_listed | reversed | unclear
                 as_listed = the ratio is the claim's intervention relative to its comparator
in_abstract:     true | false | null        (no model: value or quote found in the study abstract)
position:        int | null                 (no model: offset of the finding's evidence in the paper)
source:          {models, judge, agreement: agreed | judged | single, prompt_version}
inputs_sha256:   hash of the fields the label was made from
reviewed:        false
```

**StudyDesignLabel** (one per study that needs the fallback):
`study_id, comparisons: [{intervention, comparator, orientation}], source, reviewed`.

**Estimate** (in `synthesis.json`): claim id, study id, question key, drill-down keys (single
drug, specific outcome), measure family, value and interval as index versus comparator, the
value as reported, `direction_source` (wording | from_study_design | unknown), labels, data
source, flags, and for the pick: `primary: true`, `decided_by`, `single_drug_estimate`.

## Rules to implement exactly

**Measure family** (`measures.py`): HR covers HR, aHR, sHR (flag `subdistribution`); RR covers
risk ratio and aRR; OR; IRR covers rate ratio and aIRR. Everything else is `other`. Built on
`mismatch/effect_measures.resolve_effect_measure`.

**Direction** (`direction.py`), in order:
1. Stated comparison (`estimate_attributes.comparison_direction`) parsed as "A vs B" and matched
   to the claim's two arms gives as_listed or reversed. Unparseable or unmatched gives nothing.
2. The label's `orientation`.
3. If 1 and 2 both give an answer and differ: unknown (`conflict`).
4. If either gives an answer: use it, `direction_source = wording`.
5. Otherwise, if the study has exactly one comparison (one unordered pair of arm classes among
   its ratio findings) and a `StudyDesignLabel` orientation for it: use it,
   `direction_source = from_study_design`.
6. Otherwise unknown.
Then: the value is shown as index versus comparator. Invert (1/x, bounds swapped) when exactly
one of these holds: orientation is reversed; the index class is the claim's comparator arm.
Neither arm, or both arms, in the index class is not a direction problem: those findings go to
the "outside the question" and "within-class" bins.

**Primary estimate** (`primary.py`), lexicographic, first difference decides and is recorded:
1. level: at the question's own level over narrower (`level`)
2. analysis type: main, then unclear, then subgroup, then sensitivity (`analysis_type`)
3. population scope: whole population over subgroup (`whole_population`)
4. adjustment: fully, partly, unclear, unadjusted (`adjustment`)
5. `author_primary` true first (`authors_call_it_primary`)
6. `in_abstract` true first (`reported_in_abstract`)
7. smaller `position` first (`earliest_in_paper`)
8. claim id, for determinism (`arbitrary`)
Only ratio estimates with a known direction compete. A study with none is listed with its other
measures or word-only findings and counted in "n studies" but not in "k with a ratio".

**Outcome type** (`grouping.py`): a cohort that has cancer (population coded under the
profile's outcome scope) makes every in-scope or death outcome "after diagnosis", with the site
taken from the cohort's cancer and the kind one of all-cause death, cancer-specific death,
recurrence or progression, other. Otherwise an outcome coded as death from cancer is "cancer
death", and any other in-scope outcome is "new cancer".

## Milestones

Each task is test-first, ends with the full suite green, and is committed to `dev`.

### M1. Label pass and primary-estimate rules (no vocabulary needed)

1. `measures.py`: families and inversion. Tests: every label seen in the GLP-1 store maps to the
   expected family; inversion swaps bounds.
2. `agent/json_chat.py`: cached JSON chat. Tests: cache hit makes no call; truncated reply is
   retried with more room; unparseable reply fails after bounded attempts; calls are metered.
3. `labels.py` and `agent/estimate_labeler.py`: two models, judge on disagreement. Tests:
   agreement, judged disagreement, one model down, invalid answer.
4. `label_run.py` and CLI `label` with `--dry-run` and `--max-cost`: numeric claims only; skips
   claims whose `inputs_sha256` is unchanged; `in_abstract` and `position` without a model.
   Tests: rerun makes no calls; dry run writes nothing and calls nothing; changed claim is
   relabelled.
5. `primary.py`. Tests: one test per rule, in order, plus the single-drug mark.
6. Study-design fallback: free part (a study's own stated comparisons), then the model part.
   Report the recovery count for the 218.

### M2. Direction, grouping and dashboard (synthetic vocabulary)

7. `vocabulary.py`, `profile.py`, the shipped profile.
8. `direction.py`.
9. `grouping.py`: population group, drug class with the tirzepatide and insulin rules,
   combination arms, non-drug comparators, outcome group and type, bins.
10. `synthesize.py` and CLI `synthesize`; ledger records under the `aggregate` phase.
11. Dashboard: synthesis view; distance tab hidden; old tabs only for stores with no synthesis.
12. `refresh`, `status` and `next_action` follow the new path.

### M3. Coding step and the real run

13. `athena.py` and CLI `vocab-index build|info`; release info from the files.
14. `agent/concept_coder.py` (prompts ported from the pilot, made protocol-neutral),
    `codes.py`, `code_run.py`, CLI `code` with `--dry-run`.
15. Build the index from `athena/`; dry run on `stores/glp1-cancer`; run if within $5.
16. `label` then `synthesize` on the GLP-1 store; check against the pilot's 37 multi-study
    groups; README section on the Athena download; check the old vocabulary's ontology IDs
    against the index.

## Review focus

Inputs the spec implies but that are easy to miss; each needs a test in the owning task.

1. A study reporting the same comparison in both orientations in different findings.
2. A finding whose interval is missing or has one bound: inversion must not crash or invent one.
3. A claim with no comparator (single-arm or "ICO" frame): never given a direction.
4. A ratio of exactly 0 or a negative "ratio": flagged, never inverted.
5. Two claims of one study with identical ranking keys: the pick is stable across runs.
