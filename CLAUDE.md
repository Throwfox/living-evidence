# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A living evidence-synthesis system for GLP-1 RA literature. The thesis (README): GLP-1 confusion is a **question–design–data mismatch** problem, so every study is decomposed into one structured schema that makes the mismatch explicit and computable. The evidence table, knowledge graph, mismatch map, and dashboard are all *renderings of that one schema*.

## Commands

```bash
pip install -e ".[dev]"                 # requires Python >=3.11
cp config.example.json config.json      # fill in API keys (gitignored)
pytest                                   # ~2,600 tests, fully offline (no network)

pytest tests/test_extractor.py                       # one file
pytest tests/test_cli.py::test_find_writes_store     # one test
pytest -m smoke                          # opt-in tests that touch real PDFs/network; auto-skip if assets absent
pytest -m "not smoke"                    # explicitly exclude them (they already auto-skip)
```

There is no separate lint/format config; correctness is enforced by the test suite.

The CLI is the product. It is a single argparse entry point — every capability is a subcommand:

```bash
python -m living_evidence.tools.schema.cli <subcommand> ...   # or the `living-evidence` console script
```

Default pipeline: `init`, `intent`, `find`, `acquire-fulltext`, `extract` (which also checks each study against its abstract), `standardize-terms`, `classify-estimates`, `group-by-question`, `dashboard`, and `refresh` (new papers through to the dashboard). `completeness-check` runs that check alone. Four commands were renamed; the old names (`fidelity`, also `abstract-check`, and `code`, `label`, `synthesize`) still work and remain the internal keys in ledgers, spend totals, store folders, bundles and web addresses, so never rename those. Names live in [step_names.py](src/living_evidence/tools/step_names.py). Also `status`, `budget`, `share`, `backup`, `decide`, `vocab-index build|info`, `export-site`, `checkpoint-bundle-import`, `review-ui`, `reviews import|record` and others. The older `normalize`, `canonicalize` and `mismatch` remain but are off the default path. Paid steps take `--dry-run` and `--max-cost`. See the README for a full end-to-end run.

Note: this repo is developed on Unix; README examples use bash and a `.venv`. On Windows use the Bash tool for those, or translate paths.

## Architecture — the parts that span files

**Two hard layers, deliberately separated (keep them separated):**

- `src/living_evidence/tools/` — **framework-agnostic Python**: schema, pipeline orchestration, sources, state ledger, CLI. No LLM and no HTTP dependency. This is what the test suite covers exhaustively.
- `src/living_evidence/agent/` — **swappable LLM backend** (OpenRouter today). Everything here sits behind the `IntelligenceAgent` Protocol in [interfaces.py](src/living_evidence/agent/interfaces.py). Step granularity is intentionally fine so the backend can be replaced cheaply.

**The CLI orchestrates; the skill shells the CLI.** The `/living-evidence` skill (in `skills/living-evidence/`) is a thin host that clarifies intent and sequences phases — it owns no business logic and every action is a call to a tested CLI subcommand. When adding a capability, add a CLI subcommand with tests; do not push logic into the skill.

**The schema is the spine.** [schema/models.py](src/living_evidence/tools/schema/models.py) defines pydantic node types — `Study`, `Claim`, `CanonicalQuestion`, `Trial` — each tagged with a `node_type` literal. Nodes persist as **JSON files** via [schema/mdio.py](src/living_evidence/tools/schema/mdio.py) (`read_node`/`write_node`), not a database. The **claim grain is outcome × population × intervention** — one study produces multiple `Claim` nodes. The synthesis steps read these nodes and write files keyed by claim id beside them: `standardize-terms` → `standard_codes/`, `classify-estimates` → `estimate_labels/`, then `group-by-question` → `synthesis/synthesis.json`, which `dashboard` renders. Grouping lists live in a profile file ([synthesis/profiles/](src/living_evidence/tools/synthesis/profiles/)); a project remembers the one named with `--profile`.

**The store is per-project and gitignored.** One **slug** = one **store dir** (`stores/<slug>/`) = one `state.json`. A store holds `studies/`, `claims/` (or `curated_claims/`), `repeats/` (findings set aside as repeats, with `record.json`), `_queue/`, `_rejected/`, `_excluded/` (findings of studies a person excluded), `trials/`, and after synthesis `standard_codes/`, `estimate_labels/`, `synthesis/`. Data, not code — everything under `stores/*` is gitignored.

**Calls at the same time.** Each paid step has `workers` (read with `workers_in`, [parallel.py](src/living_evidence/tools/parallel.py)) and runs its records, studies or terms through `side_by_side`: results in order, one worker is the calling thread, a stop lets the calls in flight finish. What a client remembers about its last call belongs to one worker, so such a client needs `for_worker`. Files several studies share are written under `run_extract`'s lock. How many calls a server gets is decided only in [model_call.py](src/living_evidence/agent/model_call.py) (one queue per address, `max_parallel`, a shared pause after a 429), so every model call must go through `send_chat`. The meter holds back a call when the money left may be needed by those in flight. Tests: `tests/test_parallel_calls.py`, `tests/test_parallel_steps.py`, with the stand-in servers of `tests/fake_models.py`.

**Pages remember, but check first.** [file_memory.py](src/living_evidence/tools/file_memory.py) keeps what was read from a file while its times, size and inode are unchanged, and [webapp/answers.py](src/living_evidence/webapp/answers.py) keeps a page's statuses, estimates and results while no file of the project changes. In memory only; the store format knows nothing of it. Objects from `shared_node`, `read_codes`, `read_label` and `answer` are shared: change a copy, never the object. Pass everything an answer rests on outside the project in `depends_on`. `tests/webapp/test_page_speed.py` fails if a second visit reads findings again.

**The check against the abstracts** (key `fidelity`, command `completeness-check`) is part of Extract, not a step: `run_extract(checker=...)` calls `check_study` once a study's findings are saved, `check_work` and `estimate_check` put it in the estimate, and a check that fails never undoes the extraction. Extract's status rests on the extraction alone. The button "Check against the abstracts" on the Extract page runs it for studies already extracted, and `/step/fidelity` redirects there. It asks one thing: is every ratio or group difference an abstract prints among the findings? [fidelity/numbers.py](src/living_evidence/tools/fidelity/numbers.py) reads the numbers, [compare.py](src/living_evidence/tools/fidelity/compare.py) settles what rules can, and a model (`settle`) sees only the rest. It never judges the authors' wording. Rates of one group and results in words are counted, never listed. `fidelity/map.json` holds each study's numbers, `matches.json` the match per finding for the dashboard; a map of the older check is read without a rerun.

**Findings added by hand** ([claims/added.py](src/living_evidence/tools/claims/added.py), `added-findings`) carry `added_by_hand` and must have a passage found in the abstract or the stored text. They are recorded in `reviews/<slug>.json` and put back after every extraction. "Has the study been read" and "waits for full text" (`reading_state` in [extract/results.py](src/living_evidence/tools/extract/results.py)) ignore them.

**Which studies count.** Pages count the studies a step could work on and say what the rest wait for ("17 studies wait for full text."). Take the numbers from `extract_results` totals or `waiting_for_full_text`, never from the number of included studies. `tests/test_studies_without_full_text.py` holds this.

**Simple and Detailed.** Every step page has both ([webapp/view_mode.py](src/living_evidence/webapp/view_mode.py), cookie `le_view`); the dashboard has one view. What Simple says comes from [step_summary.py](src/living_evidence/tools/step_summary.py) (also `summary <step>`), ranked by effect on questions with several studies. Simple shows each study, finding, term and step once: a step's full list is only in Detailed, and Simple has one line in its place (`full_list` in `_simple.html`). A link to a full list therefore needs `view=detailed` (`_full_list` in step_summary.py). `tests/webapp/test_simple_once.py` holds every page to it. Simple never hides a flag, or the cost of a step that has to run.

**Added PDFs.** [ingest/run.py](src/living_evidence/tools/ingest/run.py) files a PDF by the DOI or PMID it prints; a title is only a suggestion, and `file_pdf` files it when a person confirms (`identity_match.confirmed` in `fulltext/index.json`, which lets Extract read a text without a matching identifier). What waits is read from `fulltext/ingest/` each time, so nothing is lost; [added_pdfs.py](src/living_evidence/webapp/added_pdfs.py) keeps only the last upload's counts in memory. Filing runs as a background run (`FILING`), never next to another step.

**One dashboard model, three places.** [dashboard/model.py](src/living_evidence/tools/dashboard/model.py) turns `synthesis.json` and the findings into one view model; [render.py](src/living_evidence/tools/dashboard/render.py) draws it with the templates in `dashboard/site/` and a mode, `internal` or `public`. The Dashboard step writes `dashboard.html` (one file, which also carries the model), the app draws `/store/<slug>/dashboard` from that model with live review marks, and `export-site` ([public.py](src/living_evidence/tools/dashboard/public.py)) writes the public site to `public-site/<project>/`. The public model is an allow-list: a new field stays internal until it is named there, and `check` refuses a site with IDs, paths, keys, long passages or words that judge authors. The index page filters in the browser (`site/assets/app.js`); tests hold it to the model's own counts. A page that says how many questions have several studies takes it from `list_counts` (`several_studies` puts it in words), never from `synthesis.json`. Words of one topic are in `dashboard/words/<profile>.json`. A question's address ends in a hash of its key and must never change. No counting of studies for or against, nothing pooled, one scale for each kind of ratio. `template.html` is only for projects without question groups. The design is in `docs/design/dashboard/`; putting the site online is the user's own step (`docs/public-site.md`), never run `scripts/deploy_site.sh` or `wrangler` for them.

**The public demo.** `living-evidence-ui --demo` ([webapp/demo.py](src/living_evidence/webapp/demo.py)) serves a read-only copy without sign-in. It is an allow-list: a new route answers 403 in the demo until its pattern is in `_OPEN`, and only GET routes without side effects belong there. In templates use the `passage` filter for any text of a paper and `said` for a model's sentences, and hide costs, paths and notes when `read_only` is set. `tests/webapp/test_demo_mode.py` calls every route. Setting it up on a server is the user's own step (`docs/demo-server.md`).

**The tours.** All words are in [site/tour.json](src/living_evidence/tools/dashboard/site/tour.json); the engine is `site/assets/tour.js`. A stop finds its place by a `data-tour` mark in the templates; keep the marks when a page changes (`tests/test_tour.py`).

**Wording.** Text that people read is plain: no hype, no stock phrases, no dashes that join clauses. `python scripts/check_wording.py` lists what to reword with file and line, and `tests/test_wording.py` fails on a new hit. `scripts/wording_allowed.json` holds the exceptions with their reasons. A new place with reader-facing text goes into `READ` in the script.

**The state ledger drives the workflow.** [state/ledger.py](src/living_evidence/tools/state/ledger.py) defines `ProjectState` with a fixed `PHASES` tuple, the screening `Protocol`/`Picos`, dated `Decision`s, and source watermarks. Pipeline runs map their result dicts back onto phase status via `record_*` functions; `status` renders the phase table + the single recommended next action.

**Two gates with opposite failure policies — do not conflate them:**
- **Citation gate — fail-CLOSED.** `find` will not accept a study whose identifiers don't verify. Verification is delegated to the vendored **`citation-verify`** package at `skills/citation-verify/` (its own package, own venv, own tests). This repo **never imports it** — [digest/cite_gate_launcher.py](src/living_evidence/tools/digest/cite_gate_launcher.py) shells out via `citation_verify_cmd` and pins the tool's own interpreter. Unverifiable → `_queue/`. The pipeline refuses to run if the gate is unreachable.
- **Relevance judge — fail-OPEN.** The dual-reviewer judge ([find/relevance.py](src/living_evidence/tools/find/relevance.py), agent side in `agent/dual_reviewer_judge.py`) screens for topical fit; on judge outage a study is kept and marked unjudged. Off-topic → `_rejected/` with a reason.

**Review decisions are content-keyed and survive re-runs.** The review overlay ([review/](src/living_evidence/tools/review/)) keys human verdicts to claim content, so approve/reject/flag/correct decisions persist across re-find and re-extract. Writes are merge-safe single-verdict operations.

## Testing conventions (important — mirror these)

Tests **never touch the network**. Adapters take an **injected fetcher**; the LLM judge/extractor take an injected `post`; the citation gate is faked via `FakeGate`. When you add anything that hits PubMed / ClinicalTrials.gov / OpenRouter / BioPortal, thread the dependency through as a parameter so it can be faked — do not hardcode a real client. Reserve the `smoke` marker for the rare test that genuinely needs a real PDF or network (it auto-skips when the asset is absent).

## Config

`config.json` (gitignored; see `config.example.json`) holds the keys (`openrouter_api_key`, `ncbi_api_key`), the `relevance_judge` trio, the `extract` models and `numeric_claims_only` (`verify` defaults to the same models), `design_screen.focus`, `models.intent` (question refinement only; the older `models.classify` still works), `standard_vocab` (where the Athena download and its index live; default `athena/` and `.cache/athena-index.sqlite`, both gitignored) and `synthesis` (models under `code` for `standardize-terms` and `label` for `classify-estimates`, default profile) and `public_site` (`passage_words`, `report_url`, `version`). `workers` goes in the step's own block; `openrouter_max_parallel` and `model_servers.*.max_parallel` cap the calls in flight (default 4). Settings only the older `normalize`/`crosswalk` commands read go in a `legacy` block. Every setting the code reads must be listed in `KNOWN_SETTINGS` ([config.py](src/living_evidence/tools/config.py)); anything else in the file is reported as unread. Paid runs print their settings first ([effective_settings.py](src/living_evidence/tools/effective_settings.py)). The citation gate starts from the bundled launcher by default. With no `openrouter_api_key`, `find` runs with judging disabled rather than failing.

## Where to read more

`docs/specs/` (design + build specs, dated) and `docs/plans/` (implementation plans, dated) document every phase and feature. Start with `docs/specs/build-spec-v1.md`.
