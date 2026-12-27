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

## Tasks

Each task is test-first, ends with the full suite green (`.venv/bin/python -m pytest -q`), and
is committed to `dev`. Milestone 1 is tasks 1 to 6 (no vocabulary needed), milestone 2 is tasks
7 to 12 (synthetic vocabulary), milestone 3 is tasks 13 to 16 (Athena index and the real run).

### Task 1: Measure families and inversion

**Files:** create `src/living_evidence/tools/synthesis/__init__.py`, `measures.py`; test
`tests/test_synthesis_measures.py`.
**Produces:** `measure_family(effect) -> "HR" | "RR" | "OR" | "IRR" | "other"`;
`is_subdistribution(effect) -> bool`; `invert_ratio(value, ci) -> (value, ci)` returning
`(None, None)` for a value that is not a positive finite number, and a `None` interval when the
interval is missing, has one bound, or has a non-positive bound.
**Tests:** every effect label found in the GLP-1 store maps to the expected family (HR, sHR,
aHR, "adjusted hazard ratio", RR, aRR, OR, "rate ratio", RD, "RD (%)", "incidence rate", blank);
inversion of 0.5 (0.25, 0.8) gives 2.0 (1.25, 4.0); zero, negative and missing values.

### Task 2: Cached JSON chat over the metered transport

**Files:** create `src/living_evidence/agent/json_chat.py`; test `tests/test_json_chat.py`.
**Produces:** `JsonChat(api_key, *, post=_default_post, cache_path=None, sleep=time.sleep,
max_attempts=3)`; `ask(model, system, user, prompt_version, max_tokens=400) -> ChatAnswer`
with fields `ok, json, cached, error, usage`; attribute `calls` (requests actually sent).
Ported from `experiments/normalizer-pilot/llm_client.py`: first JSON object in the reply,
temperature 0, retry on transport error, on an unparseable reply and on `finish_reason ==
"length"` (doubling `max_tokens`), JSONL cache keyed by model, prompt version and messages.
**Tests:** a cache hit sends nothing; a truncated reply is retried with twice the room; an
unparseable reply fails after `max_attempts`; the default transport is the metered one.

### Task 3: Estimate labels and the labeller

**Files:** create `tools/synthesis/labels.py`, `agent/estimate_labeler.py`; tests
`tests/test_synthesis_labels.py`, `tests/test_estimate_labeler.py`.
**Produces:** `EstimateLabel` (fields under Data shapes, plus `population_scope: whole |
subgroup | unclear`); `label_inputs(claim) -> dict` (the fields shown to the model: the four
facet labels, finding effect, value, interval and quote, estimate attributes, estimand causal
contrast and analysis population, adjustment method, number of confounders, outcome
`is_primary`); `inputs_sha256(inputs)`; `read_label(store, claim_id)`, `write_label(store,
label)`. `EstimateLabeler(chat, model_a, model_b, judge_model).label(inputs) -> ModelLabel`:
both models answer; identical answers are accepted (`agreed`); otherwise the judge decides
(`judged`); one model failing leaves the other's answer (`single`); both failing raises
`LabelerUnreachable`. Values outside the allowed sets become `unclear`.
**Tests:** agreement, judged disagreement, one model down, both down, out-of-vocabulary values.

### Task 4: The label pass and the `label` command

**Files:** create `tools/synthesis/label_run.py`; modify `tools/schema/cli.py`,
`tools/cost/prices.py` (add the three default label models); tests
`tests/test_synthesis_label_run.py`, `tests/test_cli_label.py`.
**Produces:** `plan_labels(store) -> dict` (claims to label, already labelled, planned calls,
estimated cost; reads only); `run_labels(store, labeler) -> dict`; `abstract_reports(body,
finding) -> bool | None`; `evidence_position(claim) -> int | None`. CLI: `living-evidence label
--store S [--dry-run] [--max-cost USD]`.
**Behaviour:** numeric active claims only; a claim whose `inputs_sha256` matches its stored
label is skipped; `in_abstract` and `position` are computed without a model and refreshed on
every run; a labeller failure for one claim is recorded and the run continues.
**Tests:** a rerun makes no calls; a changed claim is relabelled; the dry run writes nothing and
calls nothing; non-numeric claims get no label; a failing claim does not stop the run.

### Task 5: Primary-estimate rules

**Files:** create `tools/synthesis/primary.py`; test `tests/test_synthesis_primary.py`.
**Produces:** `Candidate` (claim id, `at_question_level`, `analysis_type`, `population_scope`,
`adjustment`, `author_primary`, `in_abstract`, `position`); `choose_primary(candidates) ->
Pick(claim_id, decided_by, single_drug_estimate)`; `RULES` (the ordered rule names under "Rules
to implement exactly"). `decided_by` is the first rule on which the pick beats the runner-up,
or `only_estimate`. `single_drug_estimate` is true when no candidate is at the question level.
**Tests:** one per rule, each built so only that rule separates the two candidates; order of
rules; stability across input order; the single-drug mark.

### Task 6: Study-design fallback for direction

**Files:** modify `labels.py`, `label_run.py`, `agent/estimate_labeler.py`; tests alongside.
**Produces:** `StudyDesignLabel`; `study_comparisons(claims) -> list` (unordered arm-label
pairs among a study's ratio findings); `orientation_from_stated(claims)` (free: the orientation
a study's own stated comparisons agree on); `StudyDesignLabeler.label(study_inputs)` (model:
reads the abstract and the arm labels, returns the reference arm or unclear). Stored in
`estimate_labels/_studies/<study_id>.json`. Used only for studies with exactly one comparison.
**Tests:** single comparison with consistent stated findings; mixed orientations give unclear;
several comparisons give nothing; the model part is called only when the free part gives
nothing.
**Report:** how many of the 218 findings with no stated comparison each part recovers.

### Task 7: Vocabulary interface and grouping profile

**Files:** create `tools/synthesis/vocabulary.py`, `profile.py`,
`profiles/diabetes-drugs-cancer.json`; tests.
**Produces:** `Concept(concept_id, vocabulary, code, name, concept_class)`; `Vocabulary`
protocol (`concept(id)`, `ancestors(id) -> set`, `atc_classes(id) -> list[Concept]`);
`InMemoryVocabulary`; `Profile` (population rules, drug class level and overrides, non-drug
comparators, outcome scope, sites, composites, index classes) and `load_profile(name_or_path)`.

### Task 8: Direction

**Files:** create `tools/synthesis/direction.py`; test. Implements "Direction" above.

### Task 9: Grouping

**Files:** create `tools/synthesis/codes.py`, `grouping.py`; tests. Implements the question
key, the outcome type rules and the bins, against `InMemoryVocabulary`.

### Task 10: Synthesize

**Files:** create `tools/synthesis/synthesize.py`; CLI `synthesize`; ledger under `aggregate`.
Writes `synthesis/synthesis.json`.

### Task 11: Dashboard

**Files:** modify `tools/dashboard/build.py`, `template.html`. Synthesis view; distance tab
hidden; old tabs only for stores with no synthesis.

### Task 12: Default path

**Files:** modify `tools/schema/cli.py` (`refresh`), `tools/state/ledger.py` (`next_action`).

### Task 13: Athena index

**Files:** create `tools/synthesis/athena.py`; CLI `vocab-index build|info`. Paths from config.
Release info from `VOCABULARY.csv` when present, else from the latest concept start dates.

### Task 14: Coding step

**Files:** create `agent/concept_coder.py`, `tools/synthesis/code_run.py`; CLI `code`. Prompts
ported from the pilot and made protocol-neutral; the pilot's local layer becomes profile data.

### Task 15: Real coding run on the GLP-1 store

Build the index from `athena/`; `code --dry-run`; run if within $5.

### Task 16: Real synthesis, checks and documentation

`label`, then `synthesize`, then `dashboard` on the GLP-1 store; compare with the pilot's 37
multi-study groups; README section on the Athena download; check the old vocabulary's ontology
IDs against the index.

## Review focus

Inputs the spec implies but that are easy to miss; each needs a test in the owning task.

1. A study reporting the same comparison in both orientations in different findings.
2. A finding whose interval is missing or has one bound: inversion must not crash or invent one.
3. A claim with no comparator (single-arm or "ICO" frame): never given a direction.
4. A ratio of exactly 0 or a negative "ratio": flagged, never inverted.
5. Two claims of one study with identical ranking keys: the pick is stable across runs.
