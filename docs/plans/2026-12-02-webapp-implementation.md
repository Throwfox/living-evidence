# Web App for Local Use — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A local, single-user web app that runs the current pipeline (protocol → find → full text → extract → fidelity → code → label → synthesize → dashboard, plus refresh) with background runs, cancel, estimate-then-confirm for every paid step, setup checks, and a traceable dashboard.

**Architecture:** Extend the existing FastAPI app. Long steps run on a worker thread through a job registry copied from `lit-search-embase-wos` (one run per project, polled progress) and extended with cancel. Paid steps are metered by a per-run `CostMeter` that the job owns, so cancel and budget caps stop the run the same way. The step logic is shared with the CLI, never re-implemented in routes.

**Tech Stack:** Python 3.11+, FastAPI, Jinja2, vanilla JavaScript (polling), pytest + FastAPI TestClient, Node (page-script tests), Chrome for the walkthrough.

**Spec:** `docs/specs/2026-12-02-webapp-design.md`

## Global Constraints

- Commit everything to `dev`. No new branches, no PRs, no merges into `main`, no rebase or force-push of `dev`. `lit-search-embase-wos` stays unchanged (copy files out of it with `git show`).
- Ask the owner before any paid model call. Tests never touch the network; model calls are faked through injected `post`/fetch or monkeypatched step functions.
- Never show the OpenRouter key: pages say only whether it is set.
- One run per project at a time; a second start is refused with a plain message.
- Every paid step (find, extract, fidelity, code, label) shows its estimate and needs a confirmation before it runs. Free steps (full-text fetch, PDF filing, synthesize, dashboard, index build) run without one.
- Cancel stops before the next model call; finished work and saved answers are kept. Find and fidelity start over when rerun: their Cancel button and summary say "a rerun starts again and pays again".
- No sign-in when bound to 127.0.0.1, ::1 or localhost; sign-in required for any other host. Cross-site form posts are refused with or without sign-in.
- The old normalize, canonicalize, mismatch, vocabulary and review pages leave the navigation but keep working by URL.
- Out of scope: multi-user hardening, hosted deployment, review screens for codes and labels, pooling, editing profiles in the browser, surviving a server restart mid-run.

## Review Focus

1. A run keeps going when the tab is closed or reloaded, and the step page shows it (with progress or the final summary) when reopened.
2. Cancel during a step whose model calls run in a thread pool (code, label) stops within one call per worker, keeps saved answers, and records the spend so far in the project ledger.
3. A run that hits the project budget ends with a summary saying so, records its spend once, and leaves the next run refused until the budget is raised.
4. Two tabs pressing Run on the same project: one run starts, the other gets "already running" and no second job.
5. A cross-site POST to the local app (no sign-in) is refused, so another web page cannot start a paid run.

---

### Task 1: Cancel in the cost meter, and metering in worker threads

**Files:**
- Modify: `src/living_evidence/tools/cost/meter.py`
- Modify: `src/living_evidence/tools/synthesis/code_run.py`, `src/living_evidence/tools/synthesis/label_run.py` (thread pools)
- Test: `tests/test_cost_meter_cancel.py`

**Interfaces:**
- Produces: `class RunCancelled(BudgetExceeded)` with `reason="cancelled"`; `CostMeter.cancel() -> None`; `CostMeter.cancelled: bool`; `CostMeter.check()` raises `RunCancelled` after `cancel()`.
- Produces: pool tasks in `run_codes`/`run_labels` run inside `contextvars.copy_context()`, so `active_meter()` in a worker returns the caller's context meter.

- [ ] **Step 1: Failing tests** — `test_a_cancelled_meter_stops_before_the_next_call` (`meter.cancel(); with pytest.raises(RunCancelled): meter.check()`; `RunCancelled` is a `BudgetExceeded`); `test_code_run_workers_see_the_callers_meter` (inside `metering_in_context(meter)`, a fake coder records `active_meter()` per label; `run_codes(..., workers=4)`; every recorded meter `is meter`); same for `run_labels` (`test_label_run_workers_see_the_callers_meter`).
- [ ] **Step 2: Run** `.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_cost_meter_cancel.py` — Expected: FAIL (`RunCancelled` missing; workers see `None`).
- [ ] **Step 3: Implement** the cancel flag (checked first in `check()`), and submit pool work as `pool.map(lambda item: copy_context().run(fn, item), items)` (one fresh copy per task).
- [ ] **Step 4: Run** the test file and the whole suite — Expected: PASS.
- [ ] **Step 5: Commit** `feat(cost): cancel a run before its next model call; meter calls in worker threads`.

### Task 2: Job runner with cancel and a per-run budget

**Files:**
- Create: `src/living_evidence/webapp/jobs.py` (from `git show origin/lit-search-embase-wos:src/living_evidence/webapp/jobs.py`)
- Modify: `src/living_evidence/webapp/app.py` (`app.state.jobs = JobRegistry()`)
- Test: `tests/webapp/test_jobs.py` (registry tests from the same branch, adapted; new cancel and budget tests)

**Interfaces:**
- Consumes: `CostMeter`, `RunCancelled`, `metering_in_context`, `make_emitter`, `finalize_progress`, `total_spent`, `price_table`.
- Produces:
  - `RunControl(on_progress: Callable[[dict], None], meter: CostMeter)`; `on_progress` raises `RunCancelled` once the job is cancelled.
  - `Job` fields: `slug, stage, started, done, error, result, finished, cancelled: bool, stopped: str | None` (`"cancelled"` / `"budget"` / `None`), `spent_usd: float`.
  - `JobRegistry.start(slug, stage, store_dir, run: Callable[[RunControl], Any], *, cfg: dict | None = None) -> Job` — raises `JobBusy`; builds the meter with the project's remaining budget (raises `BudgetUsedUp` before starting when none is left); runs `run(control)` inside `metering_in_context(meter)` on the worker thread; on `RunCancelled` sets `stopped="cancelled"`, on any other `BudgetExceeded` `stopped="budget"`; always adds the meter's spend to `state.spend_usd[stage]`.
  - `JobRegistry.cancel(slug) -> bool`, `.get(slug)`, `.running(slug)`, `.wait(slug, timeout)`.

- [ ] **Step 1: Failing tests** — the copied registry tests (`test_registry_refuses_a_second_job_for_the_same_store`, `test_registry_captures_errors_and_frees_the_store`) adapted to `run(control)`; plus `test_cancel_stops_at_the_next_model_call_and_keeps_the_spend` (fake run calls `metered_send` with a fake `send` that returns a body with `usage.cost=0.01`, waits on an event, calls again; after `cancel()` the job ends with `stopped == "cancelled"`, `spent_usd == 0.01`, and `state.json` `spend_usd["code"] == 0.01`); `test_cancel_stops_a_step_with_no_model_calls_at_its_next_progress_frame`; `test_a_used_up_budget_refuses_to_start` (`BudgetUsedUp`); `test_reaching_the_budget_ends_the_run_with_a_budget_stop`.
- [ ] **Step 2: Run** `.venv/bin/python -m pytest -q -p no:cacheprovider tests/webapp/test_jobs.py` — Expected: FAIL (module missing).
- [ ] **Step 3: Implement** by copying the file, then adding `RunControl`, cancel, the per-run meter and the spend recording. Keep the copied docstring's one-run-per-store rule.
- [ ] **Step 4: Run** the test file and the whole suite — Expected: PASS.
- [ ] **Step 5: Commit** `feat(web): background job runner (from lit-search-embase-wos) with cancel and a per-run budget`.

### Task 3: Estimates for find and fidelity

**Files:**
- Modify: `src/living_evidence/tools/sources/pubmed.py`, `src/living_evidence/tools/cost/estimate.py`
- Test: `tests/test_estimate_find_fidelity.py`

**Interfaces:**
- Produces: `count_pubmed(query: str, *, api_key: str | None = None, fetch=_default_fetch, mindate: str | None = None) -> int` (ESearch `rettype=count`; same date handling as `search_pubmed`); `estimate_screening(n_records: int, models: Mapping[str, str], prices) -> dict` (keys `expected`, `high`, `per_record`, `basis`; two reviewer calls per record plus the tiebreaker on 25% of records; per-call tokens `(2_200, 300)`, recorded from this project's fracture find run); `estimate_fidelity(n_studies: int, model: str, prices) -> dict` (one call per study with findings, `(6_000, 1_500)` tokens).

- [ ] **Step 1: Failing tests** — `test_count_pubmed_asks_only_for_the_count` (fake fetch asserts `rettype=count` in the URL, returns `{"esearchresult": {"count": "24"}}`; result `24`); `test_screening_estimate_scales_with_records` (prices for the three judge models; 24 records gives `expected > 0`, `high == round(expected * 1.5, 4)`, and 48 records doubles it); `test_fidelity_estimate_is_one_call_per_study`; `test_an_unpriced_model_is_reported_not_guessed`.
- [ ] **Step 2: Run** the file — Expected: FAIL.
- [ ] **Step 3: Implement** the three functions.
- [ ] **Step 4: Run** the file and the suite — Expected: PASS.
- [ ] **Step 5: Commit** `feat(cost): free PubMed count and estimates for screening and fidelity`.

### Task 4: One shared module for the synthesis steps

**Files:**
- Create: `src/living_evidence/tools/schema/steps.py`
- Modify: `src/living_evidence/tools/schema/cli.py` (import from `steps.py`; behaviour unchanged)
- Test: existing CLI tests (`tests/test_cli_synthesis_path.py`, `tests/test_synthesis_athena.py`, `tests/test_cli_label.py`, `tests/test_dashboard_checkpoint.py`) plus `tests/test_steps_module.py`

**Interfaces:**
- Produces (moved from `cli.py`, renamed public): `StepError`, `profile_for(store, cfg, explicit, *, remember)`, `synthesis_models(cfg, step)`, `open_vocabulary(cfg, cfg_path)`, `code_step(store, cfg, cfg_path, *, profile_name=None, workers=8, dry_run=False, on_progress=None)`, `label_step(store, cfg, *, workers=8, dry_run=False, on_progress=None)`, `synthesize_step(store, cfg, cfg_path, *, profile_name=None)`, `create_dashboard_checkpoint(store) -> int` (the body of the `checkpoint-create` handler). `on_progress` is passed through to `run_codes`/`run_labels`.

- [ ] **Step 1: Failing test** — `test_the_cli_and_the_steps_module_share_one_implementation` (`cli._code_step is steps.code_step` is not required; instead assert `cli` no longer defines `_code_step` and that `steps.code_step` exists with the signature above).
- [ ] **Step 2: Run** it — Expected: FAIL.
- [ ] **Step 3: Move** the functions; `cli.py` calls them. No behaviour change.
- [ ] **Step 4: Run** the suite — Expected: PASS (all existing CLI tests unchanged).
- [ ] **Step 5: Commit** `refactor: the synthesis steps live in one module shared by the CLI and the web app`.

### Task 5: The pipeline step registry for the web app

**Files:**
- Create: `src/living_evidence/webapp/pipeline.py`
- Test: `tests/webapp/test_pipeline_steps.py`

**Interfaces:**
- Consumes: Tasks 3 and 4; `plan_extract`/`with_estimate`, `run_extract`, `run_fidelity`, `run_acquire_fulltext`, `run_find_digest`, `next_action`, `_synthesis_staleness` (dashboard build).
- Produces:
  - `Step` dataclass: `key, title, paid: bool, restarts_on_rerun: bool, description`.
  - `STEPS: tuple[Step, ...]` in this order: `protocol, find, fulltext, extract, fidelity, code, label, synthesize, dashboard`; `find` and `fidelity` have `restarts_on_rerun=True`.
  - `estimate(step_key, store, cfg, cfg_path) -> dict | None` (`None` for free steps): `{"expected", "high", "calls", "detail", "remaining_budget"}`.
  - `runner(step_key, store, cfg, cfg_path) -> Callable[[RunControl], dict]`.
  - `summary(step_key, job: Job) -> str`: one plain sentence for success (counts and cost), cancel, budget stop and error. For find and fidelity, the cancel and budget sentences end with "Running it again starts over and pays again for the calls already made."; for extract, code and label with "Finished work is kept; running it again continues without paying again for it."
  - `step_status(step_key, store, state) -> str` in `{"done", "to run", "out of date", "waiting"}`; `next_step(store, state) -> str`; `synthesis_current(store) -> bool | None`.

- [ ] **Step 1: Failing tests** — `test_steps_are_in_pipeline_order`; `test_find_and_fidelity_say_a_rerun_pays_again_when_cancelled`; `test_extract_code_and_label_say_work_is_kept_when_cancelled`; `test_a_paid_step_has_an_estimate_and_a_free_step_has_none` (code estimate on a seeded store equals `plan_codes`); `test_step_status_follows_the_store` (fixture store: claims and codes present, no labels → code `done`, label `to run`, synthesize `waiting`); `test_an_out_of_date_synthesis_is_reported` (change a claim after synthesis → synthesize `out of date`, `synthesis_current` False).
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the file and the suite — Expected: PASS.
- [ ] **Step 5: Commit** `feat(web): the pipeline steps, their estimates, statuses and plain summaries`.

### Task 6: Step pages, confirm, run view, cancel

**Files:**
- Create: `src/living_evidence/webapp/routes/pipeline.py`; templates `pipeline/step.html`, `pipeline/_run_panel.html`
- Modify: `src/living_evidence/webapp/app.py` (include router)
- Test: `tests/webapp/test_step_pages.py`

**Interfaces:**
- Routes: `GET /store/{slug}/step/{key}`; `POST /store/{slug}/step/{key}/run` (paid steps need form field `confirm=yes`, else 400 and nothing starts); `GET /store/{slug}/run` (JSON: `running, stage, frame, elapsed_s, spent_usd, cancel_requested, done, summary, error, restarts_on_rerun`); `POST /store/{slug}/run/cancel`.
- The run panel polls `/run` every 2 s, shows progress and spend, a Cancel button (its label for find and fidelity: "Cancel (a rerun starts again and pays again)"), and the summary when done.

- [ ] **Step 1: Failing tests** (monkeypatch `pipeline.runner` with a blocking fake that reports progress and records spend) — `test_a_paid_step_shows_its_estimate_and_a_confirm_button`; `test_a_paid_step_does_not_start_without_confirmation`; `test_a_run_starts_in_the_background_and_reports_progress`; `test_a_second_run_is_refused_while_one_is_running`; `test_cancel_ends_the_run_with_a_plain_summary`; `test_the_find_cancel_button_and_summary_say_a_rerun_pays_again`; `test_the_page_shows_the_last_summary_after_a_reload`.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement** routes and templates (vanilla JS, no new dependencies).
- [ ] **Step 4: Run** the file and the suite — Expected: PASS.
- [ ] **Step 5: Commit** `feat(web): step pages with estimate and confirm, background runs, progress and cancel`.

### Task 7: Project page, navigation, budget and profile

**Files:**
- Modify: `src/living_evidence/webapp/routes/overview.py` (`GET /store/{slug}` renders the new project page), `templates/base.html` (navigation), `templates/home.html` (step and spend per project)
- Create: `templates/project.html`
- Test: `tests/webapp/test_project_page.py`

**Interfaces:**
- Routes: `POST /store/{slug}/budget` (`budget_usd` number or empty to clear); `POST /store/{slug}/profile` (`profile` = `diabetes-drugs-cancer` | `diabetes-drugs-fracture` | upload `profile_file`; an upload is validated with `load_profile` and saved as `<store>/profiles/<name>.json`, then `state.synthesis_profile` points to it).
- Navigation: Project; Protocol; Find & screen; Full text; Extract; Fidelity; Code; Label; Synthesize; Dashboard; Refresh; Checkpoints; Setup.

- [ ] **Step 1: Failing tests** — `test_navigation_follows_the_pipeline_and_drops_the_old_pages` (order as above; no links to normalize, canonicalize, mismatch, vocabulary, review); `test_the_old_pages_still_open_by_url`; `test_the_project_page_shows_statuses_next_step_and_synthesis_currency`; `test_budget_can_be_set_and_cleared_and_spend_is_shown_by_step`; `test_a_shipped_profile_can_be_chosen`; `test_an_uploaded_profile_is_validated_and_kept_with_the_project`; `test_an_invalid_profile_file_is_refused_with_its_error`.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the file and the suite — Expected: PASS (update older page tests only where they assert the old navigation).
- [ ] **Step 5: Commit** `feat(web): project page with step statuses, next step, budget and profile`.

### Task 8: Setup page

**Files:**
- Create: `src/living_evidence/webapp/routes/setup.py`, `templates/setup.html`
- Test: `tests/webapp/test_setup_page.py`

**Interfaces:**
- `GET /setup` shows four checks, each `ok` or a one-line fix: OpenRouter key (set / not set; the value is never rendered); citation gate (`resolve_gate` + `preflight_gate`); Athena index (`vocabulary_paths`, file present, `AthenaIndex.release()`; when the download is present but the index is not: Build button); default profile (`load_profile`).
- `POST /setup/athena/build` starts `build_index` as a job under the reserved slug `_setup`; the page shows its progress.

- [ ] **Step 1: Failing tests** — `test_the_key_is_reported_as_set_and_never_shown` (config key `sk-or-SECRET`; page contains "set" and not `SECRET`); `test_a_missing_key_gets_a_one_line_fix`; `test_a_gate_that_cannot_start_shows_its_reason` (monkeypatch `preflight_gate` to raise `GateUnreachable("no venv")`); `test_a_missing_index_offers_the_build_button_when_the_download_is_there`; `test_building_the_index_runs_in_the_background` (monkeypatch `build_index`).
- [ ] **Step 2–4:** run (FAIL), implement, run file and suite (PASS).
- [ ] **Step 5: Commit** `feat(web): setup page with key, gate, vocabulary index and profile checks`.

### Task 9: Full text page

**Files:**
- Create: `templates/pipeline/fulltext.html` (used by `GET /store/{slug}/step/fulltext`)
- Modify: `src/living_evidence/webapp/routes/pipeline.py`
- Test: `tests/webapp/test_fulltext_page.py`

**Interfaces:**
- Lists studies without full text: title, PMID, reason (disposition), recovery routes (from the saved full-text status and `needs_fulltext` records).
- `POST /store/{slug}/step/fulltext/run` (free, background): `run_acquire_fulltext`.
- `POST /store/{slug}/step/fulltext/upload` (PDFs): saves to `fulltext/ingest/` and runs `run_ingest` only; the page then says "Filed. Extract will include it after you confirm its estimate."

- [ ] **Step 1: Failing tests** — `test_studies_without_full_text_are_listed_with_their_reason`; `test_fetching_open_full_text_needs_no_confirmation_and_calls_no_model`; `test_an_uploaded_pdf_is_filed_and_nothing_is_extracted` (monkeypatch `run_extract` to fail the test if called).
- [ ] **Step 2–4:** FAIL, implement, PASS.
- [ ] **Step 5: Commit** `feat(web): full-text page with open-access fetch and PDF upload that only files`.

### Task 10: Dashboard in the app, and tracing an estimate to its finding and study

**Files:**
- Modify: `src/living_evidence/tools/synthesis/synthesize.py` (estimate records gain `section`, `table`, `pmid`), `src/living_evidence/tools/dashboard/template.html` (finding details on click; study link), `src/living_evidence/webapp/routes/pipeline.py`
- Create: `templates/pipeline/dashboard.html`, `templates/study.html`, route `GET /store/{slug}/studies/{study_id}`
- Test: `tests/test_synthesis_trace.py`, `tests/test_dashboard_synthesis.py` (page-script test), `tests/webapp/test_dashboard_in_app.py`

**Interfaces:**
- `section`: the `finding` evidence span's section without leading `#` marks (None when unknown); `table`: `"Table N"` when the section or quote names one.
- In the page script: clicking an estimate (pick or secondary) opens a details panel with the reported value, quote, PMID, section or table, the extracted P/I/C/O labels, and how direction was decided; its study link goes to `<app>/studies/<study_id>` (target `_top`) when the page is opened as `dashboard.html?app=<base>`, and to PubMed otherwise.
- `GET /store/{slug}/step/dashboard` frames `GET /store/{slug}/dashboard/view?app=/store/{slug}` (the store's `dashboard.html`, `Cache-Control: no-store`), with Rebuild (synthesize + dashboard) and the out-of-date notice.
- Study page: title, year, PMID and DOI links, full-text status, abstract, and its findings with quotes and sections.

- [ ] **Step 1: Failing tests** — `test_an_estimate_carries_its_section_table_and_pmid`; `test_clicking_an_estimate_shows_its_quote_and_source` (Node harness on real `run_synthesis` output: click a pick, panel text contains the quote, `PMID`, the section); `test_inside_the_app_the_study_link_opens_the_study_page`; `test_the_study_page_lists_the_findings_with_their_quotes`; `test_the_dashboard_opens_inside_the_app_with_its_switches`.
- [ ] **Step 2–4:** FAIL, implement, PASS.
- [ ] **Step 5: Commit** `feat: dashboard inside the app; each estimate opens its finding, quote, source and study`.

### Task 11: Refresh page

**Files:**
- Create: `templates/pipeline/refresh.html`; modify `routes/pipeline.py`
- Test: `tests/webapp/test_refresh_page.py`

**Interfaces:**
- `GET /store/{slug}/step/refresh`: the free PubMed count of records since the watermark (`count_pubmed(..., mindate=watermark)`), the screening estimate, Confirm; the run is the incremental find (`mindate`, then the watermark advances). After it, the page lists the remaining steps in order, each with its own estimate and Confirm, as on their step pages.

- [ ] **Step 1: Failing tests** — `test_refresh_counts_only_new_records_and_asks_before_screening`; `test_after_the_search_refresh_lists_the_next_steps_with_estimates`.
- [ ] **Step 2–4:** FAIL, implement, PASS.
- [ ] **Step 5: Commit** `feat(web): refresh as a guided run, asking before each paid step`.

### Task 12: Checkpoints

**Files:**
- Modify: `templates/checkpoints.html`, `src/living_evidence/webapp/routes/checkpoints.py`
- Test: `tests/webapp/test_checkpoints_page.py` (extend), `tests/webapp/test_checkpoint_transfer.py` (existing; must keep passing)

**Interfaces:**
- `POST /store/{slug}/checkpoints/create-dashboard` calls `steps.create_dashboard_checkpoint` (refused with the CLI's message when there is no synthesis); the export page then lists the dashboard checkpoint.

- [ ] **Step 1: Failing test** — `test_a_dashboard_checkpoint_can_be_created_and_exported_from_the_page`.
- [ ] **Step 2–4:** FAIL, implement, PASS (existing transfer tests unchanged).
- [ ] **Step 5: Commit** `feat(web): create a dashboard checkpoint from the checkpoints page`.

### Task 13: One command to start it; sign-in only beyond this computer

**Files:**
- Modify: `src/living_evidence/webapp/app.py`
- Test: `tests/webapp/test_local_start.py`

**Interfaces:**
- `is_local_host(host: str) -> bool` (127.0.0.1, ::1, localhost); `run()` sets `auth_enabled = not is_local_host(args.host)` unless `--auth/--no-auth` is given; `--open/--no-open` (default open) opens `http://<host>:<port>/` once the server is up; `free_port(host, start=8000) -> int`.
- Without sign-in the middleware still refuses cross-site non-GET requests (`Sec-Fetch-Site: cross-site` or a foreign `Origin`), and, when local, requests whose `Host` header is not local.

- [ ] **Step 1: Failing tests** — `test_local_hosts_need_no_sign_in_and_others_do`; `test_a_cross_site_post_is_refused_without_sign_in`; `test_a_foreign_host_header_is_refused_when_bound_locally`; `test_the_next_free_port_is_used_when_8000_is_taken`.
- [ ] **Step 2–4:** FAIL, implement, PASS.
- [ ] **Step 5: Commit** `feat(web): one-command local start that opens the browser; sign-in only beyond this computer`.

### Task 14: Walkthrough in Chrome, fixes, README

**Files:**
- Modify: whatever the walkthrough shows is confusing or broken (each fix test-first); `README.md` (section "Opening the web app")

- [ ] **Step 1:** Start `living-evidence-ui` on the real `stores/` (GLP-1 × cancer and fracture projects). In Chrome, as a new user: Projects → Setup → GLP-1 project page → each step page (estimates only; no Confirm on paid steps) → Synthesize and Dashboard (free) → click an estimate → its study → Checkpoints → the fracture project → Full text (list and upload form) → Refresh (count only). Screenshot each page and read them.
- [ ] **Step 2:** For each problem: failing test, fix, suite green, commit.
- [ ] **Step 3:** README section: start command, what Setup checks, the step pages, estimate-then-confirm, cancel, the dashboard, local versus networked use.
- [ ] **Step 4:** Whole suite, push, check CI on `dev`.
- [ ] **Step 5: Commit** `docs(readme): opening the web app`.
