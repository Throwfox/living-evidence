# Experiments, 2026-11-17 to 2026-11-27

Scripts and summary results from two investigations on the 2026-10-27 GLP-1 / cancer run (109 studies). Nothing here is imported by `src/`. The pipeline changes that came out of this work are in the commit "Add standalone full-text acquisition, protocol-neutral prompts, floats-group tables" and are described in `docs/acquisition-protocol-20261127.md`.

| Folder | What it is | Read first |
| --- | --- | --- |
| `extraction-qa/` | CI check, pipeline vs gold standard, prompt pilot, three-paper full-pipeline A/B (old vs new code) | `README.md`, then `results/full_pipeline_20261127/implementation_review_zh.md` |
| `frozen-run-20261219/` | The 94-paper frozen extraction run used in the manuscript (code `a6cc730`): how to load its checkpoint bundle, run supervisor and scoring scripts, the script that recomputes the manuscript's numbers, run records | `frozen-run-20261219/README.md` |
| `normalizer-pilot/` | Normalization against standard vocabularies (OMOP/Athena: SNOMED, RxNorm, RxNorm Extension, ATC), plus a local layer for composite outcomes | `results/W1_progress_20261122.md` |

## Status of the numbers

- Raw and curated claim counts are system output, not accuracy.
- The 45% and 40% → 67% figures in `extraction-qa/README.md` come from loose numeric matching and are not strict recall.
- The three pilot papers (PMIDs 42389160, 39796706, 41257737) have been used for development; treat them as a dev set.
- The normalizer pilot is offline analysis of the 10/27 curated claims. It is not wired into `tools/normalize`.

## Not in git

| Item | Why | Where |
| --- | --- | --- |
| Per-paper stores, raw model responses and API cache of the three-paper pilot (about 70 MB) | Contain article full text | Mengshan's machine, `extraction-qa/results/full_pipeline_20261127/` |
| Row-level gold comparison (`gold_vs_pipeline.csv`, `extraction_vs_gold_20261118.xlsx`) | Contains gold annotations for papers reserved for testing | Mengshan's machine |
| `judge-check/answer_key_DO_NOT_SEND.csv` | The blinded MD review has not come back | Mengshan's machine |
| Athena vocabulary files and the SQLite index | License: each user downloads their own bundle | athena.ohdsi.org, then `normalizer-pilot/build_athena_index.py` |
| `config.json` | Holds API keys | Local only |

## Running the scripts

The scripts were written against one local layout, so pass paths explicitly:

- The 10/27 checkpoint payload is expected at `~/living-evidence-work/fidelity-v3-20261027/payload`.
- `extraction-qa/full_pipeline_pilot.py` takes `--payload`, `--baseline`, `--candidate` and `--key-config`. Its defaults point at sibling folders that do not exist in this repo; use the repo root as `--candidate` and a checkout of `extract-review-unified-workspace-20261027` as `--baseline`.
- `normalizer-pilot/llm_client.py` reads the OpenRouter key from the `config_path` argument (never from the environment) and caches every call on disk.
- `extraction-qa/replay_working_pilot.py` replays the pilot from the API cache with the network disabled and stops on a cache miss. It needs the cache listed above.
- `extraction-qa/test_*.py` are not collected by the repo's pytest run (`testpaths = ["tests"]`); run them from inside `extraction-qa/`.
