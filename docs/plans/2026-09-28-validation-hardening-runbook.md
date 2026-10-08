# Validation hardening execution log

## Purpose

This is the task-specific runbook and execution log for the September 2026
validation-pipeline hardening work. It records decisions, evidence, changes,
verification, and unresolved risks. It must be updated at each checkpoint.

## Safety and scope constraints

- Work from branch `web-based-UI-SG` and create a new version; do not overwrite
  the previous validated run or its artifacts.
- Preserve the BigRed 200 baseline at `dai/validation_run_20260831` before any
  operation that could alter it.
- Complete work in explicit checkpoints. Stop for review between investigation,
  simple fixes, medium fixes, and hard-problem investigation.
- For normalization, stop at normalization. Do not perform reconciliation,
  clustering, or automatic vocabulary merging in this work package.
- Do not claim that local and BigRed code are identical until BigRed's current
  commit and working-tree state have been checked.

## Agreed product decisions

- **EXT-002 / claim unit:** keep granularity configurable for the user. Support
  contrast-specific claims or an outcome-population parent with explicit
  contrast-specific child estimates; do not silently force one interpretation.
- **EXT-003 / claim relevance:** formal synthesis is limited to
  protocol-specific claims. Eligible studies may retain other findings, but
  those findings must not enter formal synthesis without a claim-level
  relevance disposition.
- Apply the team's existing recommendations for the remaining decision items,
  including `0002`, `0063`, `0006`, and `012`; preserve exact mappings when the
  source issue register is brought into the local work package.
- Engineering recommendations already discussed may proceed, subject to tests
  and the checkpoint reviews in this runbook.

## Work plan and status

| Phase | Scope | Status |
| --- | --- | --- |
| 0 | Pull code and establish a clean local baseline | Complete |
| 1 | Read-only code investigation | Complete |
| 2 | Verify BigRed code state and snapshot reusable run data | Complete |
| 3 | Implement and test simple fixes | Complete after seven acceptance audits and double-check |
| 4 | Implement and test medium-complexity fixes | Complete locally; all four work packages accepted against their frozen checklists |
| 5 | Investigate three hard problems | Complete; EXT-001 accepted, EXT-002 and NOR semantic designs/checklists frozen |
| 6 | Integrated validation and acceptance review | Staged simple/medium acceptance complete; external acquisition and hard-problem acceptance remain |

## 2026-09-28 — Phase 0: local baseline

- Clean clone created at
  `code/living-evidence-web-based-UI-SG`.
- Checked out `web-based-UI-SG`, tracking `origin/web-based-UI-SG`.
- Local baseline commit:
  `70adef86a0ccecc79f769d679240c5506d64065f`.
- The older shortcut target at `D:\Research\GitHub\IUMed\living-evidence` was
  left untouched. It is on `main` and contains untracked files.
- No dependencies were installed, no tests were run, and no pipeline execution
  was started in this phase.

## 2026-09-28 — Phase 1: read-only investigation

### Repository and test surface

- Core pipeline and schemas are under `src/living_evidence/tools`.
- Model-backed adapters are under `src/living_evidence/agent`.
- `stores/*` is ignored by Git; the clean clone cannot contain the server's
  completed validation store.
- The repository contains 155 test files and approximately 731 test functions.
  Tests have not yet been executed locally.

### Confirmed findings

1. **Verifier response handling**
   - `openrouter_verifier.py` uses strict `json.loads`.
   - There is no bounded retry for malformed model responses and no retained
     raw-response/call provenance sufficient for failure diagnosis.
   - In `extract_run.py`, `VerifierUnreachable` creates an `unverified`
     verification but returns `False` for mismatch, so the claim is not
     automatically marked `needs_review`.
   - This code path explains how technical failures can appear as the reported
     21 unverified claims.

2. **Full-text coverage**
   - Extractor and verifier input is truncated to 24,000 characters.
   - There is no section-aware chunking or coverage accounting.

3. **Claim identity and claim unit**
   - Current claim IDs already include study, outcome, population,
     intervention, and comparator.
   - The current branch therefore partially addresses intervention/comparator
     collisions.
   - Claims remain flat and the ID does not explicitly represent parent-child
     claim structure, time point, analysis, or finding identity.

4. **Claim relevance**
   - Study-level relevance exists, but `Claim` has no claim-level relevance
     disposition.

5. **Normalization determinism**
   - `normalize_run.py` adds provisional entries to the shared vocabulary and
     saves it during the run, creating order dependence.
   - There is no run-local proposal pool followed by explicit review/promotion.

6. **BioPortal failure semantics**
   - `CrosswalkUnreachable` can be collapsed into an empty result and cached by
     label, conflating technical failure with a genuine no-match result.
   - The cache key lacks dimension/model/prompt/vocabulary-version context.

7. **Source identity**
   - PMC retrieval has HTTP/JSON retry behavior, but the downloaded JATS XML is
     not checked against the expected PMID, DOI, or title before it is stored
     and used for extraction.
   - The earlier citation metadata gate does not close this post-download gap.

8. **Checkpoint granularity**
   - Whole-store immutable checkpoints exist.
   - Per-call retry/resume and failure provenance are not sufficient for
     verifier and normalizer technical failures.

### Preliminary complexity grouping

- **Simple fixes:** robust JSON parsing, bounded retries, explicit technical
  failure states, model-call provenance/raw-response retention, normalization
  metrics, collision detection, BioPortal result dispositions, and retrieval /
  screening provenance improvements.
- **Medium fixes:** post-download source-identity gate, claim-level relevance
  disposition, normalization retry/checkpoint/cache improvements, and frozen
  vocabulary plus a run-local proposal pool.
- **Hard investigations:** full-text section/chunk coverage, parent-child Claim
  schema and migration, and automated vocabulary reconciliation/clustering.

## 2026-09-28 — Phase 2: BigRed baseline verification

### Known locations

- Repository: `/geode3/home/u030/hd10/BigRed200/living-evidence-web-based-UI-SG`
- Completed-run baseline: `dai/validation_run_20260831`

### Required read-only checks

- Record BigRed branch, HEAD, upstream, working-tree status, and remotes.
- Determine whether BigRed contains commits or uncommitted work not present in
  the local clone.
- Inventory the validation run without exposing secrets: total size, file
  counts, major subdirectories, reports, stores, vocabularies, and timestamps.
- Identify any symlinks or large/cache/credential-like content that must not be
  copied.
- Propose a non-overwriting snapshot destination and copy plan.

### Current state

- The local clone does not contain `dai/validation_run_20260831`.
- The read-only BigRed audit completed. It reported that neither the audit nor
  its preliminary attempt modified any server file.
- BigRed is on `web-based-UI-SG`, tracking `origin/web-based-UI-SG`, at
  `70adef86a0ccecc79f769d679240c5506d64065f`. This exactly matches the clean
  local clone's HEAD. The audit deliberately did not fetch, so this comparison
  is to the locally known remote-tracking state rather than a new GitHub fetch.
- BigRed's working tree is not clean. Six tracked vocabulary files are modified:
  `comparators.json`, `confounders.json`, `data_sources.json`,
  `interventions.json`, `outcomes.json`, and `populations.json`.
- BigRed also has approximately 9,592 untracked paths. The audit attributed
  9,588 to the frozen run, plus `dai/state.json`, `dai/protocol.json`,
  `dai/PROTOCOL_TO_KEYWORDS_REVIEW.md`, and `Haoran/`.
- The frozen run contains 9,589 ordinary files totaling 187,279,452 bytes
  (about 187.3 MB), plus one symlink. It contains no Git-tracked files; the run
  is operational evidence rather than part of the branch commit.
- Top-level frozen-run inventory:
  - `00_manifest`: 3 files, 3,861 bytes;
  - `01_search`: 4 files, 766,262 bytes;
  - `02_pipeline_store`: 9,555 files, 186,105,289 bytes;
  - `02_pipeline_store_failed_gate_env`: 13 files, 43,032 bytes;
  - `02_screening`: 1 file, 104 bytes;
  - `03_runtime`: 5 files, 141,381 bytes;
  - `04_reporting`: 8 files, 219,523 bytes.
- Confirmed `02_pipeline_store` components include 7,535 checkpoint files,
  262 rejected records, 457 canonical-question files, 1,097 claim files,
  92 full-text files, and a 44,025,481-byte mismatch artifact.
- The exact symlink target, credentials-risk inventory, large-file tail, and
  copy exclusion list were truncated from the first returned report. A bounded
  follow-up was requested but did not produce a second server turn. These must
  be resolved before copying the frozen run.
- No server files have been copied or changed.

### Phase 2 stop/go assessment

- **Go:** code identity is sufficiently established for investigation and later
  patch development because local and BigRed HEADs match exactly.
- **Preserve separately:** the six modified vocabulary files are valuable run
  outputs/state and must be captured as data provenance, not mistaken for
  clean branch source code or silently committed.

### Snapshot execution and verification

- Direct read-only SSH access was restored using the configured host alias
  `bigred200` (`bigred200.uits.iu.edu`).
- A new, non-overwriting local snapshot was created at
  `dai/server_snapshots/2026-09-28_bigred_validation_run_20260831`.
- The local validation-run snapshot contains 9,588 files totaling 187,140,188
  bytes.
- Two items were intentionally excluded:
  - the external `03_runtime/citation-vault/config.json` symlink, whose target
    is outside the frozen run and may contain environment configuration;
  - the 139,264-byte ignored runtime cache
    `03_runtime/citation-vault/.cache/citation-verify/cache.db`.
- These two exclusions exactly reconcile the local inventory with the server
  inventory of 9,589 ordinary files / 187,279,452 bytes plus one symlink.
- The six modified vocabulary files and three `dai` working-state files were
  copied separately under `server_worktree_state` and were not merged into the
  clean local source tree.
- The two 44,025,481-byte mismatch maps have matching server/local SHA-256:
  `5eafbf205ecd9dd0e81a7f899a07ecfb1df9a179d9a971b610a25073ab489420`.
- No local link/reparse point exists under the validation-run snapshot, and the
  excluded `config.json` path is absent.
- Detailed copy scope and exclusions are recorded in `SNAPSHOT_MANIFEST.md` at
  the snapshot root.
- No server source file was modified. The only local source-tree change so far
  is this execution log.

### Phase 2 result

- Phase 2 is complete.
- The next checkpoint is Phase 3 planning and implementation of simple fixes.
  No simple fix has been started.

## 2026-09-28 — Phase 3: pre-change test baseline

- Created branch `validation-hardening-2026-09-28` from
  `70adef86a0ccecc79f769d679240c5506d64065f`.
- Created ignored `.venv` with Python 3.12.14. The machine's default Python
  3.9.13 was not used because the project requires Python 3.11 or newer.
- Installed the declared `dev` and `ui` extras into `.venv`.
- A `dev`-only test attempt stopped during collection because Web UI tests need
  FastAPI from the separate `ui` extra. This is a dependency-grouping note,
  not a code-test failure.
- Full baseline command: `.venv\\Scripts\\python.exe -m pytest -q`.
- Full baseline result: **733 passed, 1 skipped, 1 failed** in 34.63 seconds.
- Baseline failure:
  `tests/test_cite_gate_launcher.py::test_repo_root_config_fallback`.
  The test expects a repository-root `config.json`, but that file is ignored by
  Git and is absent in the clean local clone. The launcher therefore reports
  `cite_verify_home not set`. This predates Phase 3 code changes and must remain
  distinguishable from regressions introduced by this work.
- No pipeline source code had been modified when this baseline was recorded.

### Simple-fix execution order

1. Verifier response parsing, bounded retry, technical-failure semantics, and
   review routing.
2. Verifier/model-call provenance sufficient to diagnose malformed or failed
   calls without silently losing the raw response.
3. BioPortal result dispositions and normalization failure metrics.
4. Claim-ID collision detection and retrieval/screening provenance checks.

Each item will receive focused tests before the full suite is rerun.

### Simple fix 1 — verifier technical-failure handling

Status: **implemented and tested**.

Intended behavior:

- Accept valid verdict objects returned directly, in Markdown JSON fences, or
  with brief surrounding prose.
- Retry verifier and dual-verifier judge failures with a bounded two-attempt
  budget and short bounded backoff.
- After retry exhaustion, retain the Claim but classify the check as
  `technical_failure`, set `needs_review=true`, and add an explicit review
  reason.
- Count technical failures separately from substantive mismatch/unsupported
  verdicts, including in the project-state ledger.
- Put technical failures into the correctness review tier instead of allowing
  them to disappear among ordinary unverified claims.

Files changed:

- `src/living_evidence/agent/openrouter_verifier.py`
- `src/living_evidence/agent/dual_verifier.py`
- `src/living_evidence/tools/pipeline/extract_run.py`
- `src/living_evidence/tools/review/queue.py`
- `src/living_evidence/tools/schema/models.py`
- `src/living_evidence/tools/state/ledger.py`
- `tests/test_verifier.py`
- `tests/test_extract_run.py`
- `tests/test_review_queue.py`
- `tests/test_state_ledger.py`

Compatibility notes:

- Existing `verified`, `mismatch`, and `unsupported` semantics are unchanged.
- `technical_failure` is a new Verification status string. The Verification
  schema already stores status as a string, so old records remain readable and
  no destructive migration is required.
- `verify_mismatches` continues to count only substantive verdicts.
  `verifier_technical_failures` is a new, separate result/ledger count.

Verification:

- Focused verifier/extract/review/ledger suite: **36 passed** in 3.24 seconds.
- Full regression excluding the pre-existing repository-config baseline test:
  **736 passed, 1 skipped, 1 deselected** in 30.89 seconds.
- The deselected test is
  `test_repo_root_config_fallback`, whose clean-clone failure was recorded
  before this change.
- One existing Starlette/httpx deprecation warning remains; it is unrelated to
  this work.

Next stop/go decision:

- Simple fix 1 is ready for review.
- Simple fix 2 (model-call provenance and bounded raw-response retention) has
  not started at this checkpoint.

### Simple fix 2 — verifier call provenance

Status: **implemented and tested in the combined simple-fix batch**.

- Verifier checks now record UTC check time, backend, model, actual attempt
  count, failure type, and an attempt-level call trace.
- Each trace entry records its role/component, outcome, a bounded error message,
  and at most 2,000 characters of raw response. Prompts, request headers, and API
  keys are not stored.
- Failed attempts are retained even when a later retry succeeds, so malformed
  responses are diagnosable rather than silently erased.
- Dual verification combines A, B, and judge traces. A judge outage that falls
  back to the more severe A/B verdict is explicitly recorded as
  `judge_unreachable_fallback`.
- The review queue exposes these diagnostics for flagged claims.

Compatibility:

- New Verification fields are optional. Existing stored Verification objects
  remain readable.
- Trace size is bounded by both the two-attempt limit and the per-response
  character cap.

### Simple fix 3 — BioPortal dispositions and normalization metrics

Status: **implemented and tested in the combined simple-fix batch**.

- BioPortal lookups now distinguish `found`, `no_match`, `no_overlap`, and
  `unreachable` paths internally and expose separate run counters.
- A temporary `CrosswalkUnreachable` result is no longer cached as an empty
  ontology match. A later attempt can contact the service again.
- Stable lookup caching is keyed by dimension plus normalized label, preventing
  a label result from one vocabulary dimension from being reused silently in
  another.
- Added run metrics for fields attempted, vocabulary-prefilter matches,
  normalizer matches, normalizer technical failures, BioPortal no-match,
  no-overlap, technical failures, fallback use, and cache hits.
- Tier-2 data-source/confounder unmapped results are now included in the
  `unmapped` count instead of only generating review reasons.
- The new metrics are written into the normalization phase ledger.

Scope boundary:

- Existing vocabulary mutation/backfill behavior is unchanged in this simple
  batch. Freezing vocabulary and using a run-local proposal pool remain Phase 4
  medium-complexity work.

### Simple fix 4 — Claim ID collision safety

Status: **implemented and tested in the combined simple-fix batch**.

- If two extracted drafts produce the same current five-part Claim ID, both
  estimates are preserved instead of the later file silently overwriting the
  earlier file.
- The first keeps the base ID; later colliding estimates receive deterministic
  technical IDs derived from the draft content and occurrence.
- Every affected claim is flagged for review with an explicit collision reason,
  and `claim_id_collision_claims` is reported and written to the extract ledger.

Scope boundary:

- This is loss-prevention and detection, not the final Claim-unit model. It does
  not decide parent/child semantics or silently choose a granularity. That
  remains the agreed user-configurable hard-design item.

### Simple fix 5 — retrieval and screening provenance

Status: **implemented and tested in the combined simple-fix batch**.

- Study provenance now records retrieval time, retrieval query, and source
  adapters.
- Digest and extraction updates preserve retrieval provenance when advancing
  `fetched` from abstract to full text.
- Relevance decisions now record screening time and method:
  `design_rule`, `judge`, `judge_unreachable`, `judge_class_rule`, or `rescreen_class_rule`.
- Existing stored Study/Relevance objects remain readable because all new fields
  are optional or defaulted.

### Combined Phase 3 verification

- Directly affected test set: **99 passed** in 4.00 seconds.
- An interim regression excluding the documented clean-clone configuration
  failure produced **743 passed, 1 skipped, 1 deselected**.
- The pre-existing `test_repo_root_config_fallback` fixture was then made
  self-contained: it now creates a synthetic repository-root config and tests
  `_skill_home()` resolution directly. It no longer depends on a developer's
  ignored, potentially secret `config.json` or a live citation-vault install.
- Final unfiltered regression: **744 passed, 1 skipped** in 32.04 seconds.
- `python -m compileall -q src` passed.
- `git diff --check` passed. Git emitted only the repository's existing Windows
  line-ending conversion warnings.
- One existing Starlette/httpx deprecation warning remains unrelated.

### Phase 3 result

- The first implementation pass is present locally on
  `validation-hardening-2026-09-28`, but a later row-level audit found that
  several original acceptance criteria were only partially implemented.
- No commit, push, server deployment, or pipeline rerun has been performed.
- Phase 4 medium-complexity fixes have not started.

## 2026-09-28 — Phase 3 reopened: acceptance-level audit

The earlier “all simple fixes complete” statement was withdrawn. Passing tests
confirmed internal consistency but did not prove that every action in the
original issue rows was implemented.

### Reopened simple-scope acceptance checklist

- **RET-001/002:** ID-level retrieval ledger; retry/account for missing source
  records; explicit deduplication reason and final disposition for every input ID.
- **SCR-001:** one frozen screening-input artifact containing protocol/search
  scope/title/abstract and referenced by both screening decision and audit trail.
- **SCR-002:** retain reviewer output, backend/model, prompt version, errors,
  tiebreak input/output, and final screening decision without overwriting history.
- **EXT-005/011:** structured-output request where supported, robust parsing,
  bounded retry, explicit technical-failure state, and reported accuracy
  denominators excluding technical failures.
- **EXT-007/008:** run-scoped extraction/verification call artifacts containing
  model, prompt version, input reference, output, attempt, latency/error, and
  final-node link. Raw extractor drafts and verifier/judge traces must be kept.
- **EXT-009:** detect before persistence; collapse only truly identical drafts;
  preserve and quarantine differing collisions; retain provenance; perform a
  store-integrity scan for duplicate/overwritten Claim identities.
- **NOR-003:** matched, proposed, explicit-unmapped, unreachable, missing, and
  invalid counts by dimension, with attempted/resolved denominators.
- **NOR-007/008:** per-lookup BioPortal disposition audit plus aggregate
  crosswalk coverage; service failure, empty result, no-overlap, and grounded
  mapping must remain distinguishable.

### Explicitly outside this reopened simple scope

- DOI-based OA discovery and licensing (`EXT-010`);
- PMC/full-text source identity gate and reacquisition (`EXT-004`);
- full-document chunking (`EXT-001`);
- selectable parent/child Claim schema (`EXT-002`);
- claim-level protocol relevance (`EXT-003`);
- cause-specific scientific verification policy (`EXT-006/012`);
- normalization retry/circuit breaker/checkpoints/completion gate
  (`NOR-001/002/011`);
- frozen vocabulary/version-aware semantic cache (`NOR-004/009`);
- proposal-pool reconciliation and versioned vocabulary delta
  (`NOR-005/006/010`).

### Reopened simple-scope implementation

Status: **implemented; second acceptance audit passed**.

- Added a shared run-scoped artifact layout at
  `_audit/runs/<phase>-<UTC>-<suffix>/`, with a manifest and phase result.
- **RET-001/002:** PubMed ESearch IDs are ledgered individually. IDs omitted
  from the bulk EFetch response are retried once by exact PMID. Each ID records
  attempts and `retrieved` or `unresolved_after_retry`; each input record also
  records its deduplication key/reason, resulting Study ID, cluster size, and
  final pipeline disposition.
- **SCR-001:** Every Study stores the exact frozen protocol, search scope,
  title, and abstract plus its SHA-256 and screening run ID. The model call uses
  those same values. The Find UI exposes the same frozen four-field object to a
  human reviewer rather than reconstructing it from mutable current state.
- **SCR-002:** Screening artifacts retain reviewer A/B output, backend/model,
  prompt version, latency, error, tiebreak input/output, rule decisions, and the
  final decision/disposition. Earlier decisions remain in the run artifact when
  a later class rule becomes the stored Study reason.
- **EXT-005/011:** Verifier requests use a JSON-schema response format while
  retaining tolerant parsing for fenced or briefly wrapped JSON. Two bounded
  attempts remain. Exhaustion produces `technical_failure`; results now report
  attempted, evaluable, status counts, and an accuracy denominator that excludes
  technical failures.
- **EXT-007/008:** Extractor A/B drafts, reconciliation output/failure, verifier
  outputs, attempt traces, model/prompt versions, latency/error, source
  hash/path references, and final Claim links are persisted per run. Stored
  source references use hashes and character counts rather than duplicating the
  full article text.
- **EXT-009:** Exact duplicate drafts collapse to one Claim with duplicate-draft
  provenance. Different drafts with the same current Claim identity retain
  deterministic distinct IDs, are flagged, and receive a quarantine artifact.
  A post-write bidirectional Study/Claim integrity scan checks IDs, filenames,
  missing links, and cross-study links.
- **NOR-003:** Results now report, by dimension, attempted, vocabulary match,
  normalizer match, proposed, explicit-unmapped, unreachable, missing, invalid,
  resolved, total denominator, and reachable denominator. Global matched,
  missing, invalid, and explicit-unmapped totals are also present.
- **NOR-007/008:** Each BioPortal lookup records dimension, label, cache use,
  service disposition, verified ontology IDs, grounded/no-overlap/no-match/
  unreachable outcome, and fallback output/error. Per-run coverage reports both
  grounded/all and grounded/reachable denominators; counters no longer leak from
  an earlier run when a normalizer instance is reused.

Backward compatibility:

- New Study/Relevance/Verification fields are optional; old JSON nodes remain
  readable without migration.
- Existing headline counters remain. New detailed/nested metrics are added to
  results and run artifacts; project PhaseState retains integer summaries.
- No existing store, server snapshot, or prior manuscript was overwritten.

Acceptance tests added or extended:

- missing-PMID retry and final disposition;
- frozen screening input, matching human/model reference, and run linkage;
- structured judge/verifier response request and decision/call trace;
- verifier technical-failure denominator exclusion;
- exact duplicate merge versus differing collision quarantine and integrity;
- by-dimension normalization denominators;
- per-lookup BioPortal dispositions and crosswalk coverage.

Verification after the reopened implementation:

- Focused retrieval/screening/extraction/normalization and web-stage suite:
  **103 passed**.
- Full unfiltered suite: **746 passed, 1 skipped** in 31.40 seconds.
- `python -m compileall -q src tests` passed.
- `git diff --check` passed; only the repository's Windows line-ending warnings
  were emitted.
- One pre-existing Starlette/httpx deprecation warning remains unrelated.

Second acceptance audit outcome:

- All eight reopened simple-scope rows above have both implementation evidence
  and an explicit test or persisted artifact path.
- The medium/hard rows listed under “Explicitly outside” remain untouched and
  are not prerequisites for closing this simple-fix checkpoint.
- No commit, push, BigRed deployment, or real pipeline rerun has been performed;
  those require a separate stop/go decision after local review.

## 2026-09-28 — Third independent simple-scope audit

The user requested an additional audit without relying on the prior pass. The
initial third-pass verdict was **not passed**: failure-path and repeated-run
inspection found several acceptance gaps that the previous happy-path tests did
not expose. Medium-complexity work remained paused while these were corrected.

Gaps found and corrected:

- **EXT-005/011:** dual-verifier A/B calls used JSON Schema, but the disagreement
  adjudication call did not. The judge now uses the same structured response
  schema, with a payload assertion in the disagreement test.
- **EXT-007/008:** a dual extractor whose A or B reviewer failed before both
  completed could expose the prior study's `last_trace`. Trace state is now
  cleared at call start and captured in each reviewer `finally` path. A repeated-
  call regression proves the failure artifact contains only the current call.
- **EXT-007/008:** a malformed reconciliation-judge response retained only the
  parse exception, not the offending response. Judge success, network failure,
  parse failure, and wrong-shape output now produce their own bounded trace with
  model, prompt version, attempt, latency, error, and response snippet.
- **EXT-009:** exact-duplicate merging compared only against the first variant
  under a base Claim ID. In an A/B/B sequence, the second B was incorrectly
  treated as another differing collision. Draft fingerprints are now indexed
  across every retained variant; the repeated B merges into the existing B and
  points to its technical Claim ID.
- **EXT-005/011:** a pluggable verifier returning an empty or unknown status
  could become an unflagged `unverified` state. The pipeline boundary now
  converts every non-approved status to `technical_failure` with
  `failure_type=invalid_verdict`, review routing, and denominator exclusion.
- **NOR-003:** `(unspecified)` required facets were counted as attempted labels,
  malformed/non-object normalizer output could abort the run, and optional RWE
  fields absent from non-RWE claims were counted as missing. Placeholders/blank
  labels now count as missing; malformed outputs count as invalid; optional RWE
  dimensions report `not_applicable`; source, resolution, and reachable
  denominators are explicit.
- **NOR-007/008:** valid JSON with an invalid BioPortal response shape escaped
  `CrosswalkUnreachable` and could stop normalization. Root and nested shape
  failures now become observable service failures. Added run-artifact checks for
  `service_unreachable` versus `valid_no_match`, plus a reused-normalizer test
  proving counters are per run rather than cumulative.

Third-pass verification:

- Expanded focused acceptance suite: **106 passed**.
- Full unfiltered suite after all third-pass corrections:
  **756 passed, 1 skipped** in 31.11 seconds.
- Added invariant checks:
  `verification_attempted == sum(verification_status_counts)` and normalization
  attempted fields equal the sum of mutually exclusive terminal states.
- `python -m compileall -q src tests` passed.
- `git diff --check` passed; only Windows line-ending conversion warnings were
  emitted.
- One existing Starlette/httpx deprecation warning remains unrelated.

Final third-pass verdict: **passed for the agreed simple scope**. The medium and
hard rows remain unchanged. No commit, push, BigRed deployment, or real-data
pipeline rerun has been performed.

## 2026-09-28 — Fourth independent simple-scope audit

The user requested one more acceptance pass before allowing medium-complexity
work to begin. This pass traced every simple issue from the original finding to
the implementation, persisted run artifact, and regression test, then checked
CLI, web, refresh/repeated-run, partial-failure, malformed-response, and legacy-
schema paths. The initial fourth-pass verdict was **not passed**; the following
remaining boundary defects were found and corrected before retesting:

- **EXT-005/011 + EXT-007/008:** when verifier A succeeded and verifier B
  exhausted its retries, the propagated technical failure retained only B's
  failed trace. The combined failure now preserves A's successful attempts and
  B's failed attempts, with component labels, models, total attempts, and the
  final failure type.
- **SCR-002 + EXT-005/011:** JSON Schema was sent in the OpenRouter payload, but
  provider routing did not require support for that request parameter. All
  screening, verification, and verifier-adjudication structured-output calls
  now set `provider.require_parameters=true`, with payload assertions. This
  follows the current OpenRouter structured-output routing guidance.
- **EXT-005/011:** syntactically valid JSON with invalid verdict field types
  (for example, a numeric reason or list-valued source value) could escape the
  parser and fail later outside the retry/incomplete-state boundary. The
  verifier now validates the full verdict shape and treats these cases as
  retryable parse failures.
- **SCR-002:** the screening judge now also rejects non-text content, invalid or
  out-of-range confidence, and non-text reasons as an observable judge failure,
  retaining the bounded raw response in its trace so the pipeline can fail open
  without losing the error.

Additional fourth-pass acceptance evidence:

- reviewer A, reviewer B, and tiebreaker traces are all present, and the
  tiebreak record explicitly retains both reviewer inputs;
- an A/B/B claim-collision sequence merges the repeated non-base B variant into
  the correct retained node;
- identical extractor drafts merge before persistence, produce one Claim file,
  and record the `identical_merged` disposition;
- CLI FIND, web FIND, and refresh paths all pass the same retrieval audit into
  the run-scoped ledger; frozen screening fields survive manual queue movement;
- newly added schema fields remain optional, so pre-hardening Study and Claim
  nodes still load.

Fourth-pass verification:

- Focused screening/verifier/extraction suite after the final corrections:
  **61 passed**.
- Full unfiltered suite: **763 passed, 1 skipped** in 31.28 seconds.
- `python -m compileall -q src tests` passed using the project virtual
  environment.
- `git diff --check` passed; only the repository's Windows line-ending warnings
  were emitted.
- One pre-existing Starlette/httpx deprecation warning remains unrelated.

Final fourth-pass verdict: **passed for all eight agreed simple-scope rows**.
The medium and hard rows remain unchanged. No commit, push, BigRed deployment,
or real-data pipeline rerun has been performed.

## 2026-09-28 — Fifth table-driven simple-scope audit

The user requested another audit against the original issue table. This pass did
not inherit the fourth-pass verdict: every action phrase in the eight agreed
simple rows was compared again with the actual model input, persisted artifacts,
failure paths, and denominator behavior. The initial fifth-pass verdict was
**not passed**; three residual edge cases were corrected:

- **SCR-001:** the frozen input and human page included `search_scope`, but when
  a rich protocol existed the OpenRouter screening prompt used the protocol,
  title, and abstract without explicitly including the database search scope.
  The prompt now carries all four frozen fields, and a captured-payload test
  verifies protocol, search scope, title, and abstract together.
- **EXT-007/008:** an extractor response that was valid JSON but had a non-array
  root raised `ExtractorUnreachable` without populating `last_trace`; therefore
  the run artifact could lose the exact failure response. Wrong-root and non-
  text extractor/reconciliation responses now create bounded failure traces.
  Successful traces also retain the full parsed raw list before non-dictionary
  items are filtered from the executable result.
- **NOR-007/008:** a BioPortal-enabled run with zero BioPortal calls reported
  zero grounded mappings but omitted its coverage denominator. Such runs now
  persist an empty lookup ledger and explicit coverage with `attempted=0`, zero
  reachable/grounded counts, and undefined ratios.

Fifth-pass row verdicts for the agreed simple scope:

- **RET-001/002 — passed:** ID ledger, exact-PMID retry, deduplication reason,
  and final pipeline disposition are persisted.
- **SCR-001 — passed:** the same four information fields reach the model and
  human view and are hash-linked to the screening run.
- **SCR-002 — passed:** reviewer/tiebreak outputs, model and prompt version,
  errors, tiebreak inputs, and final decisions remain visible.
- **EXT-005/011 — passed:** structured output, strict local shape validation,
  bounded retry, explicit technical-failure state, and evaluable-only accuracy
  denominator are enforced.
- **EXT-007/008 — passed:** extractor/reconciliation/verifier success and failure
  artifacts retain required call metadata and final-node links.
- **EXT-009 — passed:** identical collisions merge with provenance; differing
  drafts receive distinct deterministic IDs, review quarantine records, and a
  post-write store-integrity audit.
- **NOR-003 — passed:** mutually exclusive terminal counts and explicit
  denominators are reported for every dimension.
- **NOR-007/008 — passed:** grounded, valid-no-match, no-overlap, unreachable,
  cache, and zero-attempt coverage states are distinguishable.

Fifth-pass verification:

- Focused table-driven suite: **126 passed**.
- Full unfiltered suite: **767 passed, 1 skipped** in 31.29 seconds.
- `python -m compileall -q src tests` passed using the project virtual
  environment.
- `git diff --check` passed; only Windows line-ending warnings were emitted.
- One pre-existing Starlette/httpx deprecation warning remains unrelated.

Final fifth-pass verdict: **all eight agreed simple-scope rows now pass**. This
does not mean the full source table is complete: `EXT-010`, `EXT-004`, `EXT-001`,
`EXT-002`, `EXT-003`, `EXT-006/012`, `NOR-001/002/011`, `NOR-004/009`, and
`NOR-005/006/010` remain in the previously agreed medium/hard phases. No medium
work was started during this audit, and no commit, push, deployment, or real-data
rerun was performed.

## 2026-09-28 — Sixth audit with mandatory post-fix double-check

The acceptance rule changed for this and later checkpoints: conduct the audit,
fix every issue found, then restart an independent double-check before reporting
the result. A successful targeted test immediately after a fix is not itself an
acceptance verdict.

### Initial sixth-round audit and corrections

- **SCR-002:** the dual-reviewer ledger recorded a `tiebreak_input`, but the
  tiebreaker model was actually called with only protocol/title/abstract and did
  not receive reviewers A and B's decisions. The OpenRouter screening client now
  accepts an explicit adjudication block; the dual reviewer sends both decisions
  to the tiebreaker, and the retained `tiebreak_input` is the input actually sent.
- **RET-001/002:** if the bulk PubMed EFetch failed or returned malformed XML,
  `search_pubmed` aborted before exact-ID retries. Bulk failure now becomes an
  audited `batch_error`, and every requested PMID proceeds through the bounded
  individual retry path with a final disposition.
- **NOR-007/008:** a BioPortal object whose `collection` member was missing,
  non-array, or contained non-object items could be treated as a valid empty
  result. These shapes now raise `CrosswalkUnreachable`, so service/shape failure
  is not counted as `valid_no_match`.

### Independent double-check

The first double-check iteration was **not accepted**. Fresh inspection found
that an unrequested or unidentified article returned by a bulk PubMed response
could enter the pipeline even though it had no requested-ID ledger row. It also
found that a legitimate zero-result search omitted the explicit empty
`retrieved_ids` and `missing_ids` lists. Both cases were corrected:

- unrequested/unidentified batch articles are excluded from downstream records
  and retained in the audit as `excluded_unrequested`;
- a zero-ID search now writes a complete empty ledger with both final ID lists.

The double-check was then restarted from the current code rather than resumed
from the earlier partial result.

Final double-check evidence:

- Fresh table-driven suite covering all eight simple rows: **132 passed**.
- Full unfiltered suite: **773 passed, 1 skipped** in 32.52 seconds.
- `python -m compileall -q src tests` passed.
- `git diff --check` passed; only Windows line-ending warnings were emitted.
- One pre-existing Starlette/httpx deprecation warning remains unrelated.

Final sixth-round verdict: **the restarted independent double-check passed for
all eight agreed simple-scope rows**. The same medium/hard rows listed after the
fifth audit remain outside this result. No medium work, commit, push, deployment,
or real-data rerun was performed.

## 2026-09-29 — Seventh audit with independent double-check

The user requested another audit under the sixth-round acceptance rule. The
initial audit reread the implementation and persisted-artifact contracts for all
eight simple rows, including error, partial-failure, zero-result, repeated-run,
and backward-compatible paths. It did not reuse the sixth-round verdict.

Initial audit result:

- No new unmet acceptance criterion or code defect was found.
- The expanded focused suite, including queue and state-ledger persistence,
  completed with **149 passed**.
- Because the initial audit found no issue, no production or test code was
  changed during this round.

Independent double-check:

- Re-read the current run-scoped ledger/call-artifact paths and the failure
  boundaries rather than treating the focused result as acceptance.
- Full unfiltered suite: **773 passed, 1 skipped** in 34.67 seconds.
- `python -m compileall -q src tests` passed.
- `git diff --check` passed; only Windows line-ending warnings were emitted.
- One pre-existing Starlette/httpx deprecation warning remains unrelated.

Final seventh-round verdict: **the independent double-check passed for all eight
agreed simple-scope rows**. This remains a simple-scope conclusion, not a claim
that the medium/hard rows are complete. No medium work, commit, push, deployment,
or real-data rerun was performed.

## 2026-09-29 — Phase 4 medium fix 1: EXT-010 and EXT-004

Scope: DOI-based open-access discovery and post-download full-text identity.
This checkpoint deliberately did not begin the next medium issue.

Implemented behavior:

- Resolution order is local/manual, PMC, then DOI OA through the Unpaywall v2
  exact-DOI endpoint. DOI lookup is enabled only when `unpaywall_email` is
  configured.
- PMC JATS candidates must contain an exact expected PMID, DOI, or previously
  known PMCID; DOI PDF candidates must contain the exact expected PMID or DOI
  in the first page/header. Title similarity is corroborating/conflict evidence
  and never sufficient by itself.
- Candidate identifiers that conflict with the Study, title-only automated
  matches, invalid files, ambiguous licenses, closed access, landing-page-only
  results, missing results, and transient failures remain explicitly unresolved.
- DOI OA files require an explicit open license. Missing and
  `publisher-specific-oa` licenses do not authorize automatic extraction.
- Downloaded candidates first enter the run-scoped `fulltext-candidates/`
  directory. Verified sources are promoted to immutable
  `fulltext/versions/<study_id>/...` files and selected through
  `fulltext/index.json`; legacy files are not overwritten.
- Every study receives a run-scoped `fulltext-resolution/<study_id>.json`
  record with requested/candidate identity, license/source URL, checks,
  disposition, active source path, and whether extraction was allowed.
- A newly verified replacement source forces claim re-extraction even if the
  Study previously had current-schema full-text claims. This is the migration
  path needed to reacquire and rerun the 32 known mismatches without silently
  retaining claims derived from the old source.
- CLI, combined-run CLI, and web extraction paths pass the Unpaywall contact
  configuration. `fulltext_errors` distinguishes retryable acquisition errors;
  the existing `pmc_errors` field remains for backward compatibility.

Files added or materially changed for this checkpoint:

- `src/living_evidence/tools/sources/fulltext_identity.py`
- `src/living_evidence/tools/sources/doi_oa.py`
- `src/living_evidence/tools/ingest/pdf.py`
- `src/living_evidence/tools/pipeline/extract_run.py`
- `src/living_evidence/tools/sources/pmc.py`
- `src/living_evidence/tools/schema/cli.py`
- `src/living_evidence/webapp/routes/stages.py`
- `config.example.json`
- `tests/test_fulltext_identity.py`, `tests/test_doi_oa.py`, and
  `tests/test_extract_run.py`

Audit and correction cycle:

- The first targeted implementation suite passed, but code review found that a
  successfully reacquired source could still be skipped when old claims already
  carried the current schema version. That defect was fixed and covered by a
  no-overwrite/forced-rerun regression test.
- The subsequent audit restricted PDF identity evidence to the first page so a
  requested DOI appearing only in a wrong paper's reference list cannot authorize
  extraction. It also separated generic full-text transient failures from the
  backward-compatible PMC error list.

Independent double-check evidence:

- Focused full-text, identity, DOI OA, CLI, and web suite: **60 passed, 1 skipped**.
- Full unfiltered suite after all corrections: **785 passed, 1 skipped** in
  34.62 seconds.
- Direct module compilation passed.
- `git diff --check` passed; only Windows line-ending warnings were emitted.
- One pre-existing Starlette/httpx deprecation warning remains unrelated.

Checkpoint verdict: **local implementation and double-check passed for
EXT-010/EXT-004**. The 32 known affected studies have not yet been reacquired or
rerun because the frozen BigRed data has not been copied/deployed into this local
checkpoint. No commit, push, server deployment, or real-data pipeline run was
performed. The next medium issue remains paused for user review.

## 2026-09-29 — Additional independent EXT-010/EXT-004 audit

The user requested another audit because earlier review cycles had repeatedly
declared completion before uncovering additional gaps. This audit therefore
started from the original acceptance criteria and treated the prior verdict as
unproven. It combined code-path inspection, newly constructed adversarial runs,
persisted-artifact inspection, entry-point checks, and full regression.

Initial verdict: **not passed**. The fresh review found and corrected these
issues before restarting the audit:

- title-only PDF ingest could still create a trusted `fulltext/<study>.txt`;
- an expected identifier plus a conflicting identifier could pass because the
  expected value was present;
- identifiers appearing only in a later reference page could drive PDF matching;
- duplicate or conflicting exact DOI/PMID mappings could select one Study
  instead of remaining ambiguous;
- a promoted source followed by extractor failure could be skipped on retry;
- Claims backed by a rejected legacy XML could remain in the formal `claims/`
  directory and enter normalization while reacquisition was unresolved;
- the review page could fall back to a rejected legacy XML;
- an active version could be altered after promotion without checking its saved
  SHA-256;
- malformed Unpaywall metadata was not retried, known HTTP 404/410/422 responses
  were treated as transient outages, invalid downloaded bytes were not retained,
  and the open-license/URL checks were too permissive;
- a JATS record containing only identity/title metadata and no body could be
  treated as usable full text;
- transient full-text acquisition failures were not reflected as a blocked
  extraction phase or a retry message in the web flow;
- repeated-run audit records did not carry the indexed source URL/license/origin;
- manual PDF ingest could overwrite an existing converted source.

Corrections and acceptance behavior:

- PDF ingest now uses first-page exact identifiers only, keeps title-only and
  duplicate/conflicting mappings unresolved, normalizes stored DOI URLs, and
  refuses to overwrite an existing manual source.
- Identity checks reject any conflicting PMID/DOI/PMCID even when another value
  matches. Automated PDFs also require expected-title coverage in their first
  page; automated JATS requires non-empty body content.
- A rejected legacy/indexed source quarantines its prior Claim files losslessly
  under the run audit before unlinking them from the active Study. Therefore
  normalization cannot silently consume Claims known to be based on a rejected
  source.
- Promoted versions carry `extraction_pending=true` until Claim persistence
  succeeds. A failed extractor leaves the flag set, and the next run is forced
  to retry. Successful extraction clears it.
- Indexed version hashes and path containment are checked on extraction and in
  the review source panel. Hash mismatch, missing hash, traversal, or wrong
  identity prevents use.
- Unpaywall JSON parsing is retried; exact not-found HTTP statuses remain
  `not_found`; only enumerated open licenses and HTTP(S) document URLs are
  accepted. Invalid downloaded content is retained in the run candidate area
  but never promoted.
- Full-text disposition and quarantine counts are exposed in the phase ledger;
  technical acquisition failures leave Extract blocked and the web result asks
  for a retry rather than saying the stage is done.

Restarted independent double-check:

- Fresh focused acceptance suite after all corrections: **80 passed**.
- Broader CLI, web, retry, normalization-boundary, and ledger checks passed.
- Full unfiltered suite from the corrected tree: **804 passed, 1 skipped** in
  33.18 seconds.
- `python -m compileall -q src tests` passed.
- `git diff --check` passed; only Windows line-ending warnings were emitted.
- The only warning remains the pre-existing Starlette/httpx deprecation warning.

Final additional-audit verdict: **passed for the local EXT-010/EXT-004 code and
synthetic acceptance scope after a full restart of the audit**. The production
claim remains deliberately narrower: the 92 BigRed files and 32 known mismatches
have not yet been run through this corrected code, so real-data reacquisition and
rerun remain a deployment acceptance step. No commit, push, deployment, or
real-data run was performed.

## 2026-09-29 — Third independent EXT-010/EXT-004 audit and restarted double-check

The user requested that each medium issue be made complete before moving on.
This review therefore discarded the prior pass verdict, audited EXT-010/004
again from the original acceptance criteria, corrected every finding, and then
restarted the check from the beginning.

Initial audit verdict: **not passed**. The new adversarial review found:

- a PDF whose DOI mapped to one Study and PMID to another could be assigned by
  DOI priority instead of remaining ambiguous;
- source quarantine and stale-claim pruning trusted a Study's links enough to
  delete a Claim file actually owned by another Study;
- syntactically valid but non-object Unpaywall JSON could escape retry handling;
- two web uploads with the same filename could overwrite the staging copy;
- malformed NCBI ELink response shapes and malformed PMC XML were not retried;
- when ELink returned multiple PMC candidates, the resolver used only the first
  instead of looking for the candidate with the exact embedded PMID;
- automatically matched uploaded PDFs were converted to ordinary `.txt` files,
  causing later extraction to treat them as user-attested instead of re-running
  the automated identity and hash gate;
- a corrupt, missing, or out-of-root indexed active path could be silently
  ignored in favor of a legacy file; a malformed whole index could likewise be
  overwritten rather than blocking for repair;
- upload persistence and active-index replacement had avoidable partial-write
  windows, and the original uploaded PDF hash was not retained.

Corrections made before the restarted check:

- exact DOI and PMID evidence is combined; cross-Study or duplicate exact hits
  remain ambiguous. Decorated stored PMIDs are normalized.
- Claim removal now verifies the Claim file's own `study_id`. Cross-linked or
  unreadable files are detached but preserved and described in the quarantine
  manifest. Stale pruning uses the same ownership rule.
- Unpaywall and NCBI response schemas are validated inside bounded retry.
  Explicit not-found remains distinct from malformed/transient responses.
- Every linked PMC candidate is inspected; an XML document with the exact
  embedded PMID is preferred, and malformed/error XML cannot become a permanent
  no-full-text disposition.
- PDF ingest now stores converted text as a hash-addressed immutable version,
  retains the original PDF and both hashes, writes an active index entry, and
  forces Extract to repeat the automated identifier/title gate. Existing or
  corrupt index state is never overwritten silently.
- Active-index paths are authoritative. Traversal, missing targets, missing or
  mismatched hashes, and malformed entries cannot fall through to a different
  legacy source. A malformed entire index blocks retryably without deleting
  prior Claims.
- Index replacement is atomic, failed upload persistence rolls back its new
  artifacts where possible, and upload staging uses exclusive creation so an
  existing same-name file is never overwritten.

Restarted independent double-check evidence:

- focused full-text/identity/ingest/review/ledger suite: **99 passed**;
- expanded CLI, web, retry, normalization-boundary, and state suite:
  **138 passed**;
- full unfiltered suite: **818 passed, 1 skipped** in 30.83 seconds;
- `python -m compileall -q src tests` passed;
- `git diff --check` passed; output contained only Windows line-ending warnings;
- the sole runtime warning remains the pre-existing Starlette/httpx deprecation.

Final third-audit verdict: **the restarted local/synthetic double-check passed
for EXT-010/EXT-004**. The verdict still does not claim production acceptance:
the BigRed 92-file corpus and the 32 known mismatches have not been reacquired
and rerun with this local code. No commit, push, deployment, or real-data run was
performed. Work remains stopped before the next medium issue.

## 2026-09-29 — Fourth independent EXT-010/EXT-004 audit

The prior pass verdict was again treated as unproven. This audit restarted from
the original full-text access and exact-identity requirements, added new
adversarial cases, corrected every finding, and then restarted the verification
sequence before reporting.

Initial audit verdict: **not passed**. Newly found gaps were:

- PDF ingest checked only an existing legacy `.txt`; it could silently supersede
  an existing study-named `.xml`, `.md`, or `.pdf` source;
- uppercase `.PDF` uploads were ignored by the case-sensitive ingest scan;
- the original uploaded PDF hash was recorded but never rechecked, so the raw
  source could be changed while its derived active text still passed integrity;
- a valid PDF with no extractable text was reported as identity-ambiguous rather
  than explicitly invalid full text;
- a later `doi_oa_not_configured` result could hide a more serious local
  integrity failure in the final disposition;
- active-version promotion or post-extraction index finalization I/O failures
  could abort the whole batch instead of becoming retryable technical failures.

Corrections made before the restarted double-check:

- ingest now treats all legacy full-text extensions as existing sources and
  refuses silent replacement; PDF extension matching is case-insensitive;
- an indexed converted upload validates both the active-text hash and the
  preserved original-PDF path/hash, including containment and missing-file
  checks;
- empty rendered PDF text is always `invalid_fulltext` with an explicit error;
- final disposition ordering preserves transient, identity, integrity, and
  invalid-source failures ahead of lower-risk configuration/access outcomes;
- promotion cleans up a newly written orphan if atomic index replacement fails,
  and both promotion and finalization failures are recorded as retryable
  `fulltext_errors` without stopping the remaining studies.

Restarted independent double-check evidence:

- focused retrieval/identity/ingest/review suite: **103 passed**;
- expanded CLI, web, state, retry, re-extraction, and normalization-boundary
  suite: **144 passed**;
- full unfiltered suite: **824 passed, 1 skipped** in 30.43 seconds;
- `python -m compileall -q src tests` passed;
- `git diff --check` passed with only Windows line-ending warnings;
- the only test warning remains the pre-existing Starlette/httpx deprecation.

Final fourth-audit verdict: **the restarted local/synthetic double-check passed
for EXT-010/EXT-004**. Production acceptance remains pending the BigRed 92-file
and 32-known-mismatch reacquisition/rerun. No commit, push, deployment, or
real-data run was performed, and the next medium issue was not started.

## 2026-09-29 — Fifth independent EXT-010/EXT-004 audit

This audit again treated every earlier pass as unproven. It restarted from the
original access/identity requirements, tested new source-integrity and human-
review failure modes, corrected all findings, and discarded intermediate test
results after the last code change before rerunning the full verification stack.

Initial audit verdict: **not passed**. Newly identified gaps were:

- PDF ingest could still supersede an existing `.xml`, `.md`, or `.pdf` legacy
  source because its replacement guard covered only `.txt`;
- uppercase `.PDF` files were skipped;
- the preserved original upload's hash was recorded but not enforced;
- image-only/empty-rendered PDFs were categorized as identity-ambiguous rather
  than invalid full text;
- a later DOI configuration outcome could mask an earlier local integrity error;
- promotion/finalization storage failures could abort a batch rather than leave
  an explicit retryable state;
- when saved full text failed validation, the human Review page silently showed
  the abstract in its place, creating a risk that reviewers would treat the
  wrong document tier as the Claim's evidence;
- a truthy string such as `"false"` in malformed Unpaywall metadata and a valid
  JSON NCBI response missing `linksets` were not rejected inside retry handling.

Corrections made before the restarted double-check:

- all legacy full-text extensions now block silent replacement, and PDF suffix
  matching is case-insensitive;
- both the immutable rendered text and original uploaded PDF are path-contained
  and hash-validated before use;
- empty rendered PDFs are explicitly invalid, and final-disposition precedence
  preserves integrity/identity errors over later configuration outcomes;
- active-version promotion cleans up failed writes; promotion and finalization
  failures become retryable `fulltext_errors` without terminating the batch;
- Review payloads now distinguish `verified`, `abstract_only`, and
  `invalid_or_unavailable`. A rejected saved source produces a prominent re-run
  notice and never silently masquerades as abstract evidence;
- Unpaywall `is_oa` and NCBI ELink top-level shape are schema-validated inside
  their bounded retry loops.

Restarted independent double-check evidence after the final code change:

- focused full-text/identity/ingest/review suite: **106 passed**;
- expanded CLI, web, state, retry, re-extraction, and normalization-boundary
  suite: **147 passed**;
- full unfiltered suite: **827 passed, 1 skipped** in 33.35 seconds;
- `python -m compileall -q src tests` passed;
- `git diff --check` passed with only Windows line-ending warnings;
- the single warning remains the pre-existing Starlette/httpx deprecation.

Final fifth-audit verdict: **the restarted local/synthetic double-check passed
for EXT-010/EXT-004**. The BigRed 92-file corpus and 32 known mismatches still
require real-data reacquisition and rerun before production acceptance. No
commit, push, deployment, or real-data run was performed, and work remains
stopped before the next medium issue.

## Change log template for subsequent checkpoints

For every change, append:

- issue and intended behavior;
- files changed;
- migration/backward-compatibility impact;
- tests added or changed;
- commands executed and results;
- artifacts produced;
- unresolved risks and the next stop/go decision.

## 2026-09-30 — Integrated medium work package: EXT-003 + EXT-006/012

Frozen decisions:

- assess relevance at the Claim level independently of whole-study eligibility;
- retain all findings, but allow only `protocol_specific` Claims into formal
  synthesis;
- use cause-specific verification dispositions and keep technical/unresolved
  cases out of formal synthesis pending human review;
- require minimum content for quantitative and qualitative Claims;
- retain qualitative Claims for a separate narrative route and never count them
  as quantitative estimates;
- treat human adjudication as the validation reference and preserve it across
  machine reruns by stable content identity;
- migrate legacy Claims without the new fields to `uncertain` / `needs_review`;
- bump the extraction schema from 2 to 3 so earlier extractions are eligible for
  re-extraction rather than silently inheriting the new semantics.

Integrated implementation:

- added stored Claim-level relevance, deterministic content assessment, evidence
  type, and cause-specific verification provenance (reason, prompt/rule version,
  input reference, model/backend, trace);
- changed extractor/reconciliation prompts to classify every Claim against the
  protocol and changed verifier/judge structured output to return a specific
  cause;
- added one shared policy module used by extraction, normalization metrics,
  canonicalization, narrative/quantitative routing, and disposition counts;
- added Review UI/CLI support for explicit Claim relevance adjudication; an
  ordinary correctness approval no longer hides unresolved Claim relevance;
- made review-overlay imports and subsequent verdict changes preserve an earlier
  relevance adjudication unless a replacement is explicitly supplied;
- made extraction reruns reattach human relevance decisions by `content_key`;
- made canonicalization the formal-synthesis gate: out-of-scope, uncertain,
  insufficient, unverified, mismatch/unsupported, and technical/degraded cases
  are counted with an exclusion reason; qualitative evidence goes to
  `narrative_answered_by`, never `answered_by`;
- extended dashboard and phase-ledger statistics with quantitative, narrative,
  relevance-excluded, and cause/disposition counts.

Backward compatibility and migration:

- existing stored Claims remain readable;
- missing Claim relevance becomes `uncertain` and missing content assessment
  becomes `insufficient_content`, both visibly routed to review;
- existing CanonicalQuestion files remain readable because
  `narrative_answered_by` defaults to an empty list;
- schema version 3 triggers re-extraction where the normal pipeline has verified
  full text; until re-extraction or explicit adjudication, legacy Claims cannot
  enter formal synthesis.

Tests added or strengthened:

- same-study mixed in-scope/out-of-scope Claims;
- missing extractor relevance and legacy Claim migration;
- quantitative, qualitative, and insufficient minimum-content cases;
- cause-specific unsupported and technical verifier failures;
- formal gate exclusions plus separate narrative routing;
- normalization retention with relevance-aware counts;
- human relevance persistence through an actual forced extraction rerun;
- protection against an ordinary later verdict erasing prior relevance
  adjudication;
- unresolved relevance remaining in the Review queue after correctness approval.

Acceptance commands and final results are recorded below after the post-change
double-check. No commit, push, deployment, or BigRed production-data run was
performed in this work package.

Post-change integrated audit findings corrected before final acceptance:

- an ordinary `approve` verdict could initially clear `needs_review` for an
  unresolved relevance decision and make the Review queue skip it;
- a later human verdict without a relevance field could initially erase an
  earlier explicit relevance adjudication;
- two verifiers agreeing on status but disagreeing on cause could initially
  bypass judge adjudication;
- a degraded judge-fallback verdict could initially remain in the verification
  accuracy denominator and, if nominally verified, approach the formal gate;
- several pre-change tests constructed synthetic Claims with no relevance or
  content evidence while assuming they were synthesis-ready. Those fixtures
  were made explicit rather than weakening the new legacy fail-open rule.

All of these were corrected, and acceptance was restarted after the final code
change.

Final local acceptance matrix:

- **M2-01 PASS** — stored Claim relevance disposition and reason;
- **M2-02 PASS** — per-Claim judgment independent of Study eligibility;
- **M2-03 PASS** — only protocol-specific Claims enter formal synthesis;
- **M2-04 PASS** — uncertain and technical/degraded cases remain reviewable and
  are excluded until human resolution;
- **M2-05 PASS** — verification has cause-specific dispositions and invalid or
  inconsistent cause/status pairs fail open;
- **M2-06 PASS** — deterministic minimum-content rules gate quantitative and
  qualitative Claims;
- **M2-07 PASS** — qualitative Claims have a narrative-only route and cannot
  populate quantitative `answered_by`;
- **M2-08 PASS** — legacy Claims migrate to uncertain/incomplete review state;
- **M2-09 PASS** — reason, rule/prompt/model/input provenance and disposition
  counts are retained in nodes and run results;
- **M2-10 PASS** — Review, Normalize metrics, canonical/formal gate, dashboard,
  and phase ledger consume the same dispositions without a synthesis bypass;
- **M2-11 PASS** — human relevance adjudication survives forced extraction
  reruns and later non-relevance verdicts; only an explicit replacement changes
  it;
- **M2-12 PASS (local/synthetic)** — positive, negative, legacy, and rerun tests
  plus the full regression suite pass.

Final evidence after the last modification:

- policy plus overlay focused check: **12 passed**;
- full unfiltered suite: **837 passed, 1 skipped** in 32.19 seconds;
- `python -m compileall -q src tests` passed;
- `git diff --check` passed with Windows line-ending warnings only;
- the one pytest warning is the pre-existing Starlette/httpx deprecation;
- Ruff was not installed in the project environment, so no Ruff result is
  claimed.

Residual boundary: this is a local/synthetic acceptance, not production-corpus
acceptance. BigRed was not contacted; no external LLM/provider call, deployment,
or real-data formal-synthesis run was performed. The code is ready to proceed to
the next medium issue, while production validation remains a later execution
checkpoint.

## 2026-09-30 — NOR-001/002/011 investigation and frozen checkpoint

Status: **implemented and locally accepted; production-corpus validation not run**.

### Original failure and impact

The audited run had 1,964 populated PICO fields for which the normalization
backend was unreachable. The last 1,690 failures occurred rapidly, indicating
that the pipeline continued calling a failing dependency. Nevertheless, the
Normalize phase was marked complete and downstream synthesis remained
available.

This can create three scientifically material errors:

- a partially normalized corpus can be presented as a completed run;
- an uncoded present comparator can collapse onto the same canonical key as a
  genuinely absent comparator, and uncoded population/intervention values can
  enter a question key as `None`;
- downstream results can silently describe only the reachable subset without a
  visible completeness denominator or an explicit user override.

### Read-only code findings

- Each normalizer backend currently makes one call and raises a metadata-free
  `NormalizerUnreachable`; there is no bounded retry classification.
- `run_normalize` catches every unreachable result and continues to the next
  field. There is no circuit breaker, so a persistent outage produces a long
  cascade of near-identical failures.
- Aggregate counts distinguish unreachable fields, but there is no durable
  per-field work ledger containing backend/model, failure cause, attempts,
  timestamps, or input/config identity.
- Claim files are written incrementally, but an interrupted run has no supported
  resume cursor. Re-running starts the field traversal again.
- Whole-store `_checkpoints` are created only after the phase handler returns;
  they support rollback/versioning, not recovery inside a failed Normalize run.
- `record_normalize` always records `done`, including runs with unreachable or
  invalid fields. The web page always says “Normalize is done.”
- Direct canonicalization does not require a successful Normalize completion
  artifact. It skips an uncoded outcome, but it can still build questions with
  missing population/intervention/comparator codes.
- A prior code retained during a new backend outage is currently treated as
  usable without a separate `retained_prior_code_during_failure` disposition.

### Frozen implementation checklist (N3)

- **N3-01 — Cause-specific failures:** enrich `NormalizerUnreachable` and every
  backend adapter with backend, model, prompt version, failure type, attempt
  count, bounded diagnostic trace, and input reference. Distinguish timeout,
  rate limit, service error, authentication/configuration, parse/schema error,
  circuit-open skip, and local persistence error.
- **N3-02 — Bounded retry:** retry only retryable failures with a configured
  attempt limit and bounded backoff. Permanent authentication/configuration
  failures must not be retried per field.
- **N3-03 — Circuit breaker:** maintain closed/open/half-open state per backend.
  Open after a configurable consecutive-failure threshold, stop issuing calls
  during the cooldown, probe deliberately, and record every transition. A
  circuit-open field is retryable/incomplete, never `explicit_unmapped`.
- **N3-04 — Per-field terminal disposition:** record one mutually exclusive
  result for every applicable field: vocabulary match, backend match, proposed,
  explicit unmapped, invalid, unreachable, circuit open, missing, or not
  applicable. Retaining an earlier code during a failed refresh must be its own
  visible disposition.
- **N3-05 — Resumable work ledger:** journal work by Claim content identity,
  field path, dimension, normalized label, and run/config identity. Persist
  completed decisions and pending/retryable failures atomically enough that a
  restart reuses committed work instead of repeating successful calls.
- **N3-06 — Compatible resume only:** automatically resume the latest incomplete
  run only when its model/prompt/backend and vocabulary/run identity are
  compatible. Otherwise start a new run and retain the older audit trail. This
  checkpoint does not introduce the cross-run semantic-decision cache planned
  for `NOR-004/009`.
- **N3-07 — Idempotent recovery:** interruption between a backend response,
  Claim write, and ledger write must not duplicate proposals or silently lose a
  completed decision. Resume must produce the same terminal counts as an
  uninterrupted run.
- **N3-08 — Two completeness measures:** report technical completion for all
  applicable fields and synthesis readiness for protocol-specific Claims.
  Denominators and excluded categories must be explicit.
- **N3-09 — Formal completion gate:** default-block canonicalization when any
  protocol-specific Claim lacks a required population, intervention, or outcome
  code; a present comparator must also be coded. Technical failures, invalid
  results, and explicit-unmapped required fields all keep the gate closed.
  Missing optional comparator is allowed. Tier-2 method lists are reported but
  do not block the core PICO synthesis gate.
- **N3-10 — No bypass:** enforce the same gate in direct Python calls, CLI, web,
  and refresh workflows. A missing legacy completion artifact requires Normalize
  to be rerun rather than being assumed complete.
- **N3-11 — Honest phase state:** record Normalize as `blocked`/`incomplete`
  while retryable or required-field failures remain. UI/CLI must show causes,
  pending counts, resume action, and must not recommend Canonicalize.
- **N3-12 — Explicit override:** if partial synthesis is later required, allow it
  only through an explicit audited override. The output must carry an incomplete
  watermark and exclusion counts; no implicit fail-open path is permitted.
- **N3-13 — Audit/statistics:** retain retry histories, breaker transitions,
  processed/reused/pending counts, completion denominators by dimension, gate
  decision/reasons, and final links to affected Claims.
- **N3-14 — Acceptance tests:** cover transient recovery; permanent auth failure;
  a simulated large failure cascade that trips the breaker; interruption and
  compatible resume; incompatible resume; retained old code during outage;
  present-but-uncoded comparator; missing optional comparator; legacy store with
  no completion artifact; CLI/web/refresh/direct-call gate enforcement; explicit
  override watermark; idempotent full rerun; and the full regression suite.

### Scope boundary and stop point

This checkpoint does not implement frozen vocabulary, cross-run semantic cache,
or proposal-pool reconciliation (`NOR-004/009` and `NOR-005/006/010`). It defines
the run-identity interface those later changes must use, but does not perform
automatic vocabulary reconciliation, clustering, or merging. No implementation
code, commit, push, deployment, BigRed access, or real-data run was performed.

## 2026-09-30 — NOR-001/002/011 implementation and integrated acceptance

The frozen N3 checkpoint was implemented as one work package. Normalize now
creates a durable field plan before the first backend call, records each field's
disposition and input/config identity, retries only classified transient
failures, and stops repeated calls through independent reviewer/backend circuit
breakers. An interrupted compatible run resumes committed successful fields;
completed runs are deliberately not reused as a cross-run semantic cache.

The implementation writes:

- `_audit/normalization-work-ledger.json` for durable pending/completed work;
- run-scoped field ledger, call-event, breaker-transition, completion, and result
  artifacts under `_audit/runs/<normalize-run-id>/`;
- `normalization-completion.json` as the current technical-completion and
  synthesis-readiness certificate;
- `formal-synthesis-status.json` after canonicalization, including an explicit
  incomplete watermark and exclusions when an override was used.

Claim-node writes are now atomic sibling-file replacements. A retained prior
code during an outage remains available on the Claim but is explicitly recorded
as `prior_code_retained_during_outage` and keeps technical completion false.

The formal gate is enforced inside `build_canonical_questions`, so direct Python,
CLI, web, checkpoint replay, and refresh all converge on the same rule. A legacy
store without a compatible completion artifact is blocked and instructed to
rerun Normalize. An incomplete run records phase status `blocked`, and the web
page recommends resuming Normalize instead of Canonicalize. The only bypass is
an explicit reason-bearing override; it is audited and its red incomplete
watermark is propagated into the static dashboard.

Final N3 acceptance matrix after code review and double-check:

- **N3-01 PASS** — classified failures retain backend, model, reviewer role,
  prompt version, bounded diagnostic, attempts, Claim/path input reference, and
  retryability;
- **N3-02 PASS** — retryable failures use configurable bounded attempts and
  bounded exponential backoff; authentication/configuration failures do not
  retry;
- **N3-03 PASS** — closed/open/half-open breakers are independent by concrete
  backend/model/reviewer role, have configurable threshold/cooldown, and retain
  transitions;
- **N3-04 PASS** — mutually exclusive per-field dispositions include matches,
  proposal, explicit unmapped, invalid, unreachable, circuit-open, pending,
  missing, not-applicable, persistence failure, and retained-prior-code outage;
- **N3-05 PASS** — durable ledger keys bind Claim content identity, field path,
  dimension, normalized label, vocabulary snapshot, configuration, and run;
- **N3-06 PASS** — only the latest compatible incomplete run resumes; completed
  or incompatible runs never become the deferred `NOR-004/009` semantic cache;
- **N3-07 PASS** — work planning precedes calls, successful decisions are
  journaled before Claim persistence, Claim writes are atomic, and proposal
  replay is idempotent;
- **N3-08 PASS** — reports separate technical completion and protocol-specific
  synthesis readiness with explicit counts and failures;
- **N3-09 PASS** — core population/intervention/outcome plus any present
  comparator must be coded; an absent comparator is allowed; Tier-2 failure is
  visible but does not change core-PICO readiness;
- **N3-10 PASS** — direct, CLI, web, replay, and refresh routes cannot
  implicitly canonicalize a missing, stale, or failed completion artifact;
- **N3-11 PASS** — incomplete Normalize is `blocked`, reports cause/pending
  counts, and does not recommend Canonicalize;
- **N3-12 PASS** — override requires a reason, creates an audit record, and
  propagates watermark and exclusion counts into synthesis status and dashboard;
- **N3-13 PASS** — field/call/breaker artifacts and run results retain retries,
  reuse, pending work, dimension denominators, gate reasons, and affected Claims;
- **N3-14 PASS (local/synthetic)** — transient recovery, permanent auth failure,
  cascade breaker, half-open probe, compatible and incompatible resume,
  no completed-run cache, retained prior code, comparator rules, optional
  comparator, Tier-2 boundary, missing/stale legacy artifact, direct/CLI/web
  enforcement, override watermark, and full regression were exercised.

Final local evidence after the last implementation change:

- focused normalization resilience/regression check: **28 passed**;
- full unfiltered suite: **853 passed, 1 skipped**;
- `python -m compileall -q src tests` passed;
- `git diff --check` passed with Windows line-ending warnings only;
- the one pytest warning is the pre-existing Starlette/httpx deprecation.

Residual boundary: no BigRed access, provider call, deployment, or real-corpus
Normalize/canonicalize run was performed. The code is locally accepted against
the frozen N3 list; real-run behavior and corpus-level completion rates remain a
later production validation step.

## 2026-09-30 — Final medium issue investigation: NOR-004/009

Status: **problem inventory established; no implementation started**.

### Original signal and why it matters

The audited run normalized 4,364 populated PICO fields. It produced 279
provisional proposals, and the shared vocabulary grew from 294 to 573 entries
during the same traversal. Every semantic fallback call serialized the current
entire dimension vocabulary into its prompt. Therefore later fields received a
larger and materially different decision context than earlier fields.

`NOR-001/002/011` now prevents availability failures from being called complete,
but deliberately does not reuse decisions from a completed run. It resumes only
the latest compatible interrupted run. Consequently the prompt-growth,
order-dependence, and repeated-semantic-call problem remains open.

### Expanded problem inventory (C4)

- **C4-01 — Vocabulary is not frozen within a run.** `run_normalize` loads each
  dimension once, but every `proposed_new` is immediately inserted into that
  in-memory vocabulary and saved to the shared JSON file. The effective decision
  space therefore changes while the run is in progress.
- **C4-02 — Results depend on traversal order.** A later field can match or be
  judged against a proposal created by an earlier field, whereas reversing the
  Claim/file order can produce a different prompt, proposal, or code assignment.
  A run cannot presently be reproduced solely from its starting configuration.
- **C4-03 — Every fallback resends the full vocabulary.** OpenRouter, OpenAI,
  Anthropic, and Claude CLI adapters all rebuild `_vocab_brief(vocab)` and put
  every entry, synonym, and definition into each request. Prompt size grows with
  vocabulary size even when most entries are irrelevant to the label.
- **C4-04 — Completed semantic decisions are repeated.** The N3 ledger is a
  crash-resume journal, not a semantic cache. After a completed run, the same
  label/dimension may call the model again if it is not an exact vocabulary
  label or synonym, even when backend, prompt, and vocabulary are unchanged.
- **C4-05 — Exact matching is too narrow to absorb deterministic variants.**
  `Vocab.match` only strips outer whitespace and lowercases exact labels and
  synonyms. Punctuation, hyphenation, Unicode spacing, and other safe alias
  variants can unnecessarily reach the LLM. There is no audited deterministic
  alias layer ahead of semantic fallback.
- **C4-06 — No safe semantic-cache identity exists yet.** A correct cache key
  must bind at least normalized label, dimension, frozen vocabulary
  version/fingerprint, backend, model, reviewer topology, prompt version, and
  decision-policy/schema version. A label-only cache would silently reuse stale
  or wrong-dimension decisions.
- **C4-07 — Prompt identity is not truly versioned.** N3 audit records currently
  use a generic default prompt-version label for normalizers, but each backend
  owns duplicated prompt text without an explicit shared version constant.
  Changing instructions could therefore fail to invalidate a future cache.
- **C4-08 — No prompt/cost/performance observability.** Normalization does not
  report prompt characters/tokens, response tokens, latency, cache hit/miss,
  avoided calls, or vocabulary entries sent per call. We cannot quantify the
  present cost or prove that a later cache reduced it without changing results.
- **C4-09 — Existing caches solve different problems.** BioPortal has an
  in-memory `(dimension, label)` lookup cache, while N3 has an interrupted-run
  work ledger. Neither is a version-aware cache of the final semantic
  normalization decision, and merging them conceptually would obscure service
  provenance and invalidation rules.
- **C4-10 — Dual-reviewer caching needs an explicit level.** In dual mode,
  reviewer A, reviewer B, and the tiebreaker have different models/roles. Caching
  only by the outer normalizer name can reuse a decision after an internal model
  changes; caching only individual calls can also miss the opportunity to reuse
  an unchanged final reconciliation result.
- **C4-11 — Immediate proposals currently act like an accidental cache.** Once a
  proposal is saved, a later exact/synonym match may avoid an LLM call. That is
  not a controlled cache: it mutates scientific vocabulary state, is
  order-dependent, and gives an unreviewed proposal authority over later fields.
- **C4-12 — Run artifacts cannot reconstruct the decision context.** The N3
  artifacts retain field/config/vocabulary fingerprints and call outcomes, but
  they do not retain per-call prompt-size/usage metrics or a stable reference to
  the exact frozen vocabulary version and explicit normalizer prompt version
  needed to reproduce cache behavior.

### Impact

- **Scientific reproducibility:** identical Claims in a different order can be
  assigned against different vocabularies.
- **Consistency:** repeated labels can receive separate model judgments, while
  unreviewed early proposals influence later fields.
- **Cost and latency:** the same semantic question can be paid for repeatedly,
  and each call carries a progressively larger vocabulary prompt.
- **Availability:** unnecessary calls and prompt growth increase exposure to
  rate limits, timeouts, and context limits, even though N3 now handles those
  failures honestly.
- **Auditability:** without prompt/vocabulary versions and cache metrics, a
  cache hit cannot be shown to be safe and a changed result cannot be traced to
  the exact changed decision context.

### Boundary from the deferred hard normalization problem

The initial investigation boundary was to freeze the vocabulary snapshot used
for decisions, introduce safe deterministic aliases and version-aware semantic
reuse, and add prompt/token/latency/cache metrics while deferring all of
`NOR-005/006/010`. The later scope reassessment below supersedes that boundary:
the proposal-pool and versioned-review-delta foundation moves into this work
package, while decisions about whether the 279 proposals are atomic,
duplicates, composites, or in the wrong dimension—and any semantic merge or
publication—remain deferred.

Freezing does require raw proposals to be retained outside the active vocabulary
so they are not lost, but this work package must treat that as an append-only
proposal output, not as automated reconciliation or publication.

### Decisions to freeze before implementation

1. Whether version-aware semantic decisions may be reused across completed runs
   when every cache identity component matches, or only within one run.
2. Whether provisional/proposed decisions are cacheable across completed runs,
   or only existing-code and explicit-unmapped decisions are eligible.
3. Whether the vocabulary version is a content fingerprint only or a named
   manifest version plus fingerprint.
4. Which deterministic alias transformations are safe enough to apply without
   model or human judgment.
5. Whether to cache the final reconciled result, individual reviewer calls, or
   both in dual mode.

No code, test, commit, push, provider call, BigRed access, or production-data run
was performed for `NOR-004/009` in this investigation step.

### Frozen design decisions for NOR-004/009

The user approved the following five decisions on 2026-09-30. They are the
implementation contract for the fourth medium work package and may not be
silently relaxed during coding.

1. **Cross-run reuse is allowed only under an exact cache identity match.** A
   completed semantic decision may be reused across completed runs only when
   normalized input, dimension, named vocabulary version and content
   fingerprint, backend/model, reviewer topology and roles, prompt version,
   decision-policy/schema version, and other declared compatibility inputs all
   match. A partial or legacy key is a cache miss, never a best-effort hit.
2. **Only stable terminal decisions cross run boundaries.** Existing-code and
   explicit-unmapped decisions may be reused across compatible completed runs.
   Proposals may be reused only inside the run that created them until they have
   passed review and publication. Technical failures, invalid outputs, open
   circuits, pending work, and retained-prior-code outage states are never
   semantic-cache entries.
3. **Vocabulary identity has both a name and a fingerprint.** Each published
   vocabulary snapshot receives a human-readable manifest version and a
   SHA-256 content fingerprint. The manifest supports audit and release history;
   the fingerprint is authoritative for cache compatibility and detects content
   changes even if somebody forgets to change the display version.
4. **Deterministic aliases are deliberately conservative.** The pre-LLM alias
   layer may apply Unicode NFKC normalization, case folding, outer trim and
   internal whitespace collapse, and normalization of Unicode dash/apostrophe
   variants. It must not infer stemming, singular/plural equivalence, acronym
   expansion, word deletion, or blanket punctuation removal. Every alias is
   collision-checked within its dimension; ambiguous aliases fall through to
   semantic review and are audited rather than guessed.
5. **Dual review uses two cache levels.** The system first looks for a compatible
   final reconciliation result. On a miss, it may reuse compatible individual
   reviewer A, reviewer B, and tiebreaker decisions independently. The final
   cache identity incorporates the component-decision hashes and reconciliation
   policy version so that changing any reviewer or policy invalidates the final
   result without discarding still-compatible component evidence.

### Reassessment of NOR-005/006/010 scope

Decision status: **scope split accepted; foundation problem inventory frozen
below before implementation**. The original issue combines two different kinds
of work. Its state-management foundation is required for `NOR-004/009`; its
semantic adjudication is a hard research/governance problem and remains
deferred.

#### Include now: NOR-005/006/010 foundation

The fourth medium work package should implement these bounded prerequisites
together with `NOR-004/009`:

- hold every new proposal in an append-only, run-scoped proposal pool instead
  of inserting it into the frozen published vocabulary during Normalize;
- assign each proposal a stable run-scoped identity and retain source label,
  dimension, proposed label/code/definition, model/prompt/vocabulary identity,
  originating Claim/field references, occurrence count, and raw decision link;
- reuse the same proposal only for the same normalized label and dimension
  inside that run; do not let one unreviewed proposal become a general synonym
  or influence the semantic context for different labels;
- perform deterministic structural checks before accepting a pool record:
  required fields, allowed dimension, non-empty label/code, code collision,
  exact/conservative-alias collision against the frozen vocabulary, and exact
  duplicate/collision checks within the pool;
- quarantine conflicting pool records rather than overwrite, merge, or guess;
- emit a reviewable proposed vocabulary delta plus a manifest binding the base
  vocabulary name/fingerprint and proposal provenance; do not automatically
  publish that delta;
- keep the existing explicit review/promotion path as the publication gate, and
  make any accepted publication atomic, versioned, and fingerprinted;
- report proposal-pool, duplicate, collision, quarantine, accepted-for-review,
  and publication counts in the run audit.

These items are not optional polish. Without a run-local proposal pool, freezing
the vocabulary would either discard new proposals or continue mutating the very
snapshot claimed to be frozen. Without a versioned review delta, the pool would
be auditable but operationally stranded.

#### Defer: NOR-005/006/010 semantic reconciliation

The following work remains in the hard-problem phase:

- semantic or embedding/LLM clustering of differently worded proposals;
- deciding whether a concept is atomic or an inappropriate composite;
- deciding the correct dimension for semantically ambiguous concepts;
- automatic merge, split, synonym creation, or automatic publication;
- confidence-threshold calibration and validation against human adjudication;
- cross-version migration of existing Claim codes after semantic merge/split
  decisions.

Those decisions can change the scientific meaning and grouping of Claims. They
need evaluation data, an explicit human-reference policy, and separate
acceptance criteria. Implementing them now would collapse the medium and hard
work packages and would contradict the prior decision to postpone clustering
and reconciliation while completing normalization infrastructure first.

### Problem-led acceptance inventory: NOR-005/006/010 foundation

This inventory defines the problems that the foundation portion must close. It
is intentionally written as observable failure conditions rather than a list of
features to build. Implementing a proposal-pool class or producing a delta file
does not by itself pass the work package; each numbered failure condition must
be shown absent by the evidence stated below.

- **VPF-01 — Normalize mutates the published decision vocabulary.** Current
  evidence: `_resolve_code` calls `Vocab.add_provisional()` and `Vocab.save()` as
  soon as a normalizer returns `proposed_new`. Later fields therefore see a
  different vocabulary from earlier fields. Impact: traversal order changes the
  scientific decision context. **Pass evidence:** a run that produces proposals
  leaves every published vocabulary byte/fingerprint unchanged, while retaining
  every proposal in a separate durable artifact.
- **VPF-02 — There is no durable, authoritative proposal inventory.** New
  concepts exist only after being inserted into dimension JSON and referenced
  from Claims; there is no run-scoped record of the set proposed for review.
  Impact: proposals cannot be reconciled, counted, or reviewed without reverse
  engineering mutated vocabulary and Claim files. **Pass evidence:** every valid
  proposal has exactly one durable run-scoped pool record that survives restart
  and can be enumerated without reading the published vocabulary as a change
  log.
- **VPF-03 — Proposal identity and replay are not idempotent.** No stable key
  binds a proposal to normalized source label, dimension, frozen vocabulary,
  prompt/decision context, and run. Impact: the same observation can create
  duplicate or divergent records after repetition, resume, or changed traversal
  order. **Pass evidence:** identical compatible input reuses one pool identity,
  increments/links its occurrences without an extra proposal, and interruption
  plus resume produces the same pool and Claim references as an uninterrupted
  run.
- **VPF-04 — A proposed code can silently overwrite another vocabulary entry.**
  `Vocab.add_provisional()` assigns `entries[entry.code] = entry`; proposal
  admission does not first prove that the code is unused or semantically
  identical. Impact: an unreviewed model response can replace validated or prior
  provisional content. **Pass evidence:** neither published entries nor earlier
  pool entries are overwritten; same-code/same-content is explicitly reused,
  and same-code/different-content is quarantined with both sides preserved.
- **VPF-05 — Exact and safe-alias label collisions are not checked at proposal
  admission.** A new proposal can duplicate an existing label/synonym or another
  pool record under harmless Unicode, case, whitespace, dash, or apostrophe
  variation. Impact: duplicate concepts proliferate and later matching becomes
  ambiguous. **Pass evidence:** the approved conservative alias rules are
  applied against the frozen dimension vocabulary and the run pool; an
  unambiguous identical record is reused, while ambiguity or differing content
  is quarantined and never guessed or silently merged.
- **VPF-06 — Dimension membership is implicit rather than an enforced part of
  proposal identity.** `VocabEntry` contains no dimension field; the destination
  file is supplied externally. Impact: a proposal can be misplaced or reused
  across dimensions without an explicit detectable contract. **Pass evidence:**
  every pool identity and delta row carries one allowed dimension, cross-
  dimension reuse is prohibited, and exact code/label collisions across
  dimensions are surfaced for review. This checkpoint detects structural
  inconsistency only; semantic determination of the correct dimension remains a
  hard problem.
- **VPF-07 — Proposal provenance is insufficient for review or reproduction.**
  Central `VocabEntry` records do not retain originating Claim/field, raw input,
  model/reviewer role, prompt version, vocabulary fingerprint, decision hash,
  or raw-call link. Impact: reviewers cannot tell why a proposal exists or
  reproduce its context. **Pass evidence:** every pool row links all occurrences
  and the complete compatible decision identity to retained run/call artifacts,
  without placing sensitive raw text unnecessarily in the published vocabulary.
- **VPF-08 — Conflict and review states are not explicit.** Invalid model
  proposals may become a generic normalization failure, while code/label
  conflicts have no durable quarantine disposition. Impact: a proposal can be
  lost, retried indefinitely, or mistaken for an approved concept. **Pass
  evidence:** pool outcomes are mutually exclusive and countable—at minimum
  review-pending, exact-reused, quarantined, rejected-by-review, and published—
  with a cause and next action for every quarantine/rejection.
- **VPF-09 — Proposal collection and vocabulary publication are currently the
  same operation.** A `proposed_new` becomes immediately matchable by later
  fields, and the existing promotion command assumes provisional entries are
  already in the central vocabulary. Impact: unreviewed model output acquires
  operational authority before review. **Pass evidence:** Normalize and seed
  cannot publish or activate a proposal; only an explicit reviewer-authorized
  apply operation can change the published vocabulary, and dry-run remains the
  default.
- **VPF-10 — There is no version-bound review delta.** Existing edit input names
  codes and operations but does not bind them to the proposal pool, base
  vocabulary manifest, or exact base fingerprint. Impact: a review decision can
  be applied to a different vocabulary state from the one the reviewer saw.
  **Pass evidence:** the reviewable delta identifies its pool/run and base named
  version plus fingerprint; apply refuses stale or mismatched input and records
  the reviewer decisions and resulting version/fingerprint.
- **VPF-11 — Publication is not transaction-safe or version-complete.**
  `Vocab.save()` directly replaces one JSON file, and a multi-dimension review
  can leave some files updated if a later write fails. Backups help recovery but
  do not identify one coherent active release. Impact: readers can observe a
  mixed vocabulary release and cache invalidation becomes unreliable. **Pass
  evidence:** staged validation precedes activation; a simulated write/activation
  failure leaves the previously active manifest coherent and recoverable; a
  successful apply activates one named version/fingerprint set and preserves an
  audit/backup path.
- **VPF-12 — The seed workflow bypasses the proposed governance boundary.**
  `seed_vocab` sends collected labels to a clusterer and writes returned
  provisional entries directly into dimension files with only a code-exists
  check. Impact: fixing the main Normalize path would still leave a second route
  that republishes unchecked model output. **Pass evidence:** seed either emits
  through the same pool/delta checks or is explicitly prevented from mutating
  published vocabulary; collision, provenance, review, and publication rules are
  identical across entry points.
- **VPF-13 — A Claim can reference an unpublished proposal without a resolvable
  definition.** Once proposals move out of central vocabulary, storing only the
  proposed code on a Claim would create an orphan. Impact: downstream users can
  group by an opaque code but cannot recover its label, definition, status, or
  provenance. **Pass evidence:** every provisional Claim code resolves to either
  its frozen published entry or its run proposal record, and store-integrity
  validation reports zero orphan proposal references after fresh run, resume,
  rejection, and publication scenarios.
- **VPF-14 — Proposal governance has no complete metrics or reconciliation
  ledger.** Current summaries count `proposed_new` but not exact reuse,
  collisions, quarantines, pool size, review outcomes, delta contents, or
  publications. Impact: a run can appear successful while losing or overwriting
  proposals. **Pass evidence:** mutually reconcilable totals are reported by
  dimension and disposition, link back to proposal IDs and Claim fields, and
  prove that every observed proposal attempt ended in one recorded state.

### Required acceptance scenarios for the foundation

The implementation self-review must exercise all of the following as one
acceptance set rather than treating unit coverage of individual helpers as
sufficient:

1. two traversal orders yield the same frozen-vocabulary fingerprint, proposal
   identities, dispositions, and final Claim codes/references;
2. repeated identical labels in one run create one proposal with multiple
   occurrence links and no repeated publication-side mutation;
3. interruption immediately before and after proposal persistence resumes
   without duplicate pool rows, lost Claim links, or changed counts;
4. same-code/different-content, same-label/different-code, safe-alias ambiguity,
   and cross-dimension collision cases are preserved in quarantine without any
   overwritten record;
5. a run containing proposals leaves the published vocabulary byte-identical;
6. a delta created against an older vocabulary fingerprint is refused;
7. a simulated failure during multi-dimension publication leaves the previously
   active release coherent and recoverable;
8. seed and normal Normalize entry points obey the same non-publication and
   provenance rules;
9. integrity checks find no orphan proposal references after fresh run, resume,
   reviewer rejection, and successful publication;
10. proposal/disposition metrics reconcile exactly with pool records and Claim
    occurrence links, followed by the focused regression set and full suite.

### Closure rule and deferred meaning

Passing VPF-01 through VPF-14 permits the status **`NOR-005/006/010 foundation
passed`** only. It does not permit **`NOR-005/006/010 resolved`**. The parent
issue remains open until the deferred semantic work—cross-label semantic
deduplication, atomic-versus-composite judgment, semantic dimension judgment,
merge/split policy, validation calibration, and cross-version Claim migration—
has its own frozen problem list, implementation, and acceptance evidence.

### Traceability rule for this and earlier work

The preceding investigation, frozen decisions, implementation narratives,
acceptance matrices, test evidence, residual boundaries, and later corrective
changes in this Runbook form the authoritative change history for the current
hardening effort. Each subsequent implementation entry must name the issue IDs
and checkpoint IDs it satisfies, identify files/artifacts and behavior changed,
record failed as well as passed acceptance checks, and distinguish local
synthetic verification from BigRed or real-corpus validation. A code change is
not considered closed merely because it was implemented; its final Runbook
entry must also state the post-fix double-check result and any deferred scope.

## 2026-09-30 — NOR-004/009 plus NOR-005/006/010 foundation implementation

Status: **locally implemented and accepted against the frozen C4 and VPF
checklists; semantic reconciliation remains open as a hard problem**.

### Implemented behavior and change locations

The vocabulary used by Normalize is now a read-only snapshot with a named
version and canonical SHA-256 content fingerprint. Safe deterministic matching
uses Unicode NFKC, case folding, whitespace collapse, and Unicode dash and
apostrophe normalization; ambiguous aliases fail through rather than selecting
the first entry. Published releases can be staged under `.releases/` and made
active with a single atomic `.vocab-manifest.json` switch. Active release files
are immutable through `Vocab.save()`.

New proposals no longer call `Vocab.add_provisional()` or `Vocab.save()` during
Normalize. They enter a durable run-scoped pool under
`_audit/proposal-pools/<pool-id>.json`. The pool has stable content-based
proposal IDs, occurrence links, decision/cache identity, verdict hashes,
dimension, source labels, statuses, conflicts, and reconciled counts. Claims
retain a `proposal_refs` map while a review-pending proposal code is in use.
Conflicting, malformed, ambiguous, or cross-dimension proposals are quarantined;
if a later conflict invalidates an earlier proposal, both sides are quarantined
and the earlier temporary Claim code/reference is removed before completion is
assessed.

Each run emits `proposal-pool.json`, `proposed-vocabulary-delta.json`, and
`proposal-integrity.json` in its run audit directory. The delta is bound to its
pool, base named vocabulary version, and exact base fingerprint. Review apply is
dry-run by default, refuses stale deltas, stages every dimension before
activation, and records one release manifest. Reviewer publication updates the
Claim to the published code and removes the temporary reference; rejection
removes the temporary code/reference, adds a review reason, and makes the prior
normalization completion artifact stale through the Claim fingerprint.

Semantic normalization now has a version-aware store audit cache. Its identity
binds conservative-normalized input, dimension, named vocabulary version and
fingerprint, backend/model/implementation identity, reviewer role/topology,
prompt version, decision policy, reconciliation policy, cache schema, and
BioPortal service/ontology configuration where applicable. Existing-code and
true explicit-unmapped decisions may cross completed-run boundaries only under
an exact identity match. Proposals are run-local only; technical failures,
invalid codes, quarantines, and unresolved dual-reviewer disagreements are not
persisted as semantic decisions.

Dual review has component caches for reviewer A, reviewer B, and tiebreaker plus
a final reconciliation cache. Final entries retain component-decision hashes.
Changing reconciliation policy invalidates the final result while allowing
compatible component evidence to be reused. Wrapper construction now copies
composite normalizers rather than mutating a caller-owned instance, preventing
cache state from one store leaking into another when a BioPortal or dual
normalizer object is reused.

The four semantic backends now import one shared prompt text and explicit
`field-normalization-v2` prompt version. Each run records cache hit/miss level,
avoided calls, backend/model/role, vocabulary entries, estimated prompt
characters/tokens, response characters, latency, and component hashes in
`semantic-cache-metrics.json`; aggregate cache/prompt metrics are also in
`result.json`. Estimates are explicitly labeled as estimates when a provider
does not return token usage.

BioPortal grounding during Normalize no longer backfills and saves the frozen
vocabulary. Missing verified identifiers are retained as auditable crosswalk
backfill candidates. The standalone `seed_vocab` route now creates the same
proposal pool and version-bound review delta and cannot publish model output.

Primary implementation files:

- `tools/normalize/governance.py` — vocabulary identity, proposal pool,
  deterministic collision/quarantine, delta generation, Claim-reference
  integrity, and quarantine cleanup;
- `tools/normalize/semantic_cache.py` — exact-identity persistent/run caches,
  dual cache levels, and call/cache metrics;
- `tools/normalize/prompting.py` — shared prompt and prompt version;
- `tools/normalize/vocab.py` — conservative aliases, ambiguity handling,
  read-only snapshots, manifest resolution, atomic legacy save, and active
  release immutability;
- `tools/pipeline/normalize_run.py` — pool/cache integration, durable references,
  stale-code removal, artifacts, accounting, and completion integration;
- `tools/normalize/promote.py` — stale-delta refusal, review apply, staged
  versioned release, atomic activation, and Claim publication/rejection cleanup;
- `tools/normalize/seed.py` — non-publishing pool/delta seed route;
- `agent/*normalizer.py` and semantic backend clients — frozen BioPortal
  candidates, dual decision hashes/cacheability, and shared prompt identity;
- `tools/schema/models.py` — backward-compatible `Claim.proposal_refs` field.

### Corrective findings discovered during self-review

The first implementation pass and subsequent code review found and corrected
the following issues before acceptance:

- the system Python lacked project dependencies; all authoritative tests were
  rerun with the repository `.venv` rather than treating collection errors as
  code failures;
- BioPortal and seed remained hidden vocabulary-write paths after the main
  proposal write was removed; both were frozen/rerouted;
- a reused composite normalizer could retain an earlier store's cache wrapper;
  wrapper construction was changed to avoid caller-object mutation;
- dual disagreement without a tiebreaker looked like true explicit-unmapped and
  could have been persisted; it is now explicitly non-cacheable;
- code collision initially quarantined only the later proposal; both conflicting
  records are now quarantined and any earlier Claim reference is cleared;
- malformed proposal attempts were initially absent from pool accounting; they
  now receive a durable quarantined terminal record;
- a reviewer `skip` outcome was initially at risk of being recorded as rejected;
  only explicit publish/reject outcomes now change pool review state;
- stale provisional or other prior codes survived later explicit-unmapped,
  invalid, or quarantine outcomes; all non-outage failure paths now clear stale
  facet and Tier-2 codes, while the approved outage-retention rule is unchanged;
- one integration fixture relied on population/intervention codes absent from
  its vocabulary; the fixture now contains valid entries rather than weakening
  stale-code enforcement;
- multiple historical pools can contain the same stable proposal ID; the active
  resumed pool is now authoritative during integrity validation.

### C4 acceptance matrix: NOR-004/009

- **C4-01 PASS** — all Normalize vocabularies load read-only; proposal, BioPortal,
  and seed paths leave published vocabulary content unchanged.
- **C4-02 PASS** — frozen context and content-based proposal IDs remove traversal-
  order vocabulary growth; reversed-order synthetic runs produced identical
  proposal ID sets and vocabulary fingerprints.
- **C4-03 PASS for the frozen design** — prompts no longer grow during a run and
  repeated compatible decisions avoid calls. A genuinely novel cache miss still
  sends the fixed full dimension vocabulary; top-k retrieval was not part of the
  approved design and remains a possible performance optimization, not an
  order-dependent prompt-growth defect.
- **C4-04 PASS** — stable existing-code and explicit-unmapped decisions reuse
  across completed compatible runs; proposals and failures do not.
- **C4-05 PASS** — conservative aliases precede semantic fallback and ambiguous
  aliases never choose silently.
- **C4-06 PASS** — cache identity includes the frozen vocabulary, semantic input,
  backend/model/role/topology, prompt/policy/schema, and declared service config;
  vocabulary and prompt changes were shown to miss.
- **C4-07 PASS** — all four semantic backends share one versioned prompt source.
- **C4-08 PASS** — run artifacts contain clearly labeled prompt/token estimates,
  vocabulary size, latency, cache hit/miss/level, avoided calls, response size,
  and aggregate totals.
- **C4-09 PASS** — BioPortal lookup cache, interrupted-run work ledger, and final
  semantic cache remain separate and separately audited.
- **C4-10 PASS** — final dual cache and reviewer A/B/tiebreaker component caches
  were tested independently; policy change invalidates only the appropriate
  level.
- **C4-11 PASS** — proposals are run-local controlled cache records and never
  become active synonyms or prompt entries before publication.
- **C4-12 PASS** — metrics/cache keys link to exact vocabulary and prompt identity;
  proposal occurrences link semantic cache key/verdict hash to field work keys.

### VPF acceptance matrix: NOR-005/006/010 foundation

- **VPF-01 PASS** — proposal-producing runs are byte-stable for published
  dimension files.
- **VPF-02 PASS** — one durable run pool is the authoritative proposal inventory.
- **VPF-03 PASS** — stable proposal identity, repeated-label reuse, interruption
  recovery, and traversal reversal were exercised.
- **VPF-04 PASS** — same-code/different-content cannot overwrite a published or
  pool record; both model outputs remain auditable.
- **VPF-05 PASS** — exact and approved-alias collisions are reused only when
  unambiguous or otherwise quarantined.
- **VPF-06 PASS (structural boundary)** — dimension is mandatory in identities
  and deltas; cross-dimension code/alias collision is surfaced and publication
  requires explicit reviewer acknowledgment. Semantic dimension correctness is
  still deferred.
- **VPF-07 PASS** — proposal records include Claim/field/work occurrence links,
  decision identity, prompt/vocabulary/cache identity, verdict hash, and run
  linkage.
- **VPF-08 PASS** — review-pending, exact-reused, quarantined,
  rejected-by-review, and published states are explicit; invalid proposals have
  terminal quarantined records.
- **VPF-09 PASS** — Normalize and seed cannot activate proposals; review apply is
  explicit and dry-run by default.
- **VPF-10 PASS** — review delta binds pool and base version/fingerprint; stale
  apply is refused and resulting version/fingerprint is recorded.
- **VPF-11 PASS** — every dimension is staged before a single active-manifest
  switch; simulated pre-activation failure left the previous release active.
- **VPF-12 PASS** — seed uses the same pool, collision, provenance, delta, and
  non-publication boundary.
- **VPF-13 PASS** — fresh, resumed, quarantined, rejected, and published scenarios
  leave zero orphan proposal references; stale codes are removed outside the
  explicit outage-retention case.
- **VPF-14 PASS** — record and occurrence totals reconcile by terminal status and
  dimension; every proposal attempt, including malformed output, has an auditable
  terminal state.

### Verification evidence and residual boundary

Final local evidence after all self-review corrections:

- dedicated governance/cache/pool/publication scenarios: **21 passed** within
  `test_normalization_governance.py`;
- targeted governance plus dual/promotion integration check: **30 passed**;
- normalization/vocabulary/BioPortal selection: **134 passed**;
- final full unfiltered suite: **874 passed, 1 skipped**;
- `python -m compileall -q src tests` passed;
- `git diff --check` passed; output contained only existing Windows line-ending
  conversion warnings;
- the pytest warning is the pre-existing Starlette/httpx deprecation.

No external provider call, BigRed access, production deployment, or real-corpus
Normalize/publication run was performed. Corpus-level cache rates, token/cost
savings, proposal counts, and reviewer usability therefore remain production
validation questions. `NOR-005/006/010` is not closed as a whole: cross-label
semantic clustering/deduplication, atomic-versus-composite judgment, semantic
dimension adjudication, automated merge/split policy, threshold validation, and
cross-version semantic migration remain deferred to the hard-problem phase.

## 2026-09-30 — Staged real-corpus acceptance of simple and medium issues

Scope and evidence boundary:

- used the frozen BigRed snapshot at
  `dai/server_snapshots/2026-09-28_bigred_validation_run_20260831`;
- created only isolated acceptance stores under
  `dai/acceptance_runs/2026-09-30_simple_medium`;
- copied 2,017 live store files / 19,599,291 bytes with zero initial SHA-256
  mismatches and confirmed zero source/shadow mismatches after the read-only
  corpus checks;
- did not deploy, contact BigRed, change the frozen source, publish vocabulary,
  or treat acceptance-only normalization codes as scientific decisions;
- public PubMed access failed at DNS resolution even after the permitted retry,
  and the snapshot deliberately contains no API credentials. External
  acquisition was therefore reported as unavailable rather than passed.

Real-corpus findings reproduced exactly:

- Retrieval: 375 requested PubMed IDs, 372 parsed records, and the three known
  omissions (`31985950`, `40763222`, `30354042`). The 372 records deduplicate
  to 371 Studies with one two-record duplicate cluster.
- Screening replay: 109 accepted, 262 rejected, 44 flagged, and 65 identifiable
  tiebreak records. All 371 rows carry the same frozen input reference for human
  and model review plus decision/final-disposition provenance.
- Verification: 1,042 verified, 24 mismatch, 10 unsupported, and 21 unverified;
  all 21 unverified notes reproduce the `Extra data` parser-failure class.
- Normalization baseline: 4,364 populated PICO fields, 2,400 coded, and 1,964
  populated-but-uncoded fields with the old generic unreachable reason.
- Source identity: all 92 XML files were evaluated; exactly 32 contain identifier
  conflicts and the hardened gate allowed zero of them. It allowed 53 exact
  sources and blocked 39 total, including seven additional files without valid
  body content.
- Legacy migration: all 1,097 Claims parse and migrate to claim-level
  `uncertain` / `insufficient_content` / `needs_review`, so none silently enters
  formal synthesis.

Acceptance correction discovered and fixed:

- `EXT-009` new-write collision handling was correct, but `_store_integrity`
  did not detect duplicate Claim IDs inside a Study's `claims` list. It could
  therefore report the known corrupted legacy store as passing.
- The scanner now emits `duplicate_claim_link` with Study, Claim, and occurrence
  count. A regression test covers the legacy shape.
- The real snapshot now reports exactly the expected eight duplicate IDs, each
  occurring twice in `s_7fd331636e`; no unrelated integrity errors appeared.

Representative real-label execution:

- A 15-Claim Normalize run completed with clear per-dimension denominators. Its
  compatible rerun made zero backend calls and reused 100 persistent semantic
  decisions. Frozen vocabulary bytes did not change.
- An eight-Claim proposal run produced 46 proposal records / 53 occurrences,
  including deterministic quarantine conflicts. Pool accounting reconciled,
  the review delta matched the exact vocabulary fingerprint, zero orphan
  references remained, and the published vocabulary stayed byte-identical.
- A three-Claim policy run used frozen real Claims: one protocol-specific
  quantitative Claim entered `answered_by`, one protocol-specific qualitative
  Claim entered `narrative_answered_by`, and known non-GLP-1 Claim
  `c_487f3225f8` was excluded as out-of-scope.
- Direct canonicalization of the untouched legacy shadow was blocked because a
  normalization-completion artifact was absent. The completed 15-Claim run
  canonicalized to zero questions with all 15 uncertain legacy Claims explicitly
  excluded. The incomplete proposal run was blocked for nine incomplete fields.

Old-register staged verdict:

- all eight simple rows passed;
- medium correctness/governance passed for `EXT-003`, `EXT-006/012`,
  `NOR-001/002/011`, `NOR-004/009`, and the foundation portion of
  `NOR-005/006/010`;
- `EXT-010` remains externally unaccepted because no DOI-OA acquisition was
  possible in this environment;
- the `EXT-004` identity gate passed against all 92 real files, but the required
  reacquisition and re-extraction of the 32 affected Studies remains incomplete;
- hard `EXT-001`, hard `EXT-002`, and semantic reconciliation for
  `NOR-005/006/010` were intentionally left unaccepted.

New issue register:

- **VAL-NEW-001 — normalization work-ledger scaling.** Normalize rewrites the
  growing `normalization-work-ledger.json` after each field. A 199-Claim
  real-label proposal run reached 2,996 entries / 3,068,587 bytes and remained
  active after roughly three minutes, so the isolated run was interrupted.
  Smaller correctness runs completed and reconciled. This does not invalidate
  recovery correctness, but a full-corpus performance claim is not accepted.
  Benchmark the 1,097-Claim scale and replace per-field whole-file rewrites with
  an append-only journal or bounded atomic batches while preserving recovery.

Final double-check evidence after the `EXT-009` correction:

- targeted collision/integrity check: **3 passed**;
- targeted simple/medium suite: **245 passed**;
- final unfiltered suite: **875 passed, 1 skipped** in 42.31 seconds;
- the only warning remains the pre-existing Starlette/httpx deprecation.

The detailed row-level result and reproducible acceptance artifacts are under
`dai/acceptance_runs/2026-09-30_simple_medium`, headed by
`STAGE_ACCEPTANCE_REPORT.md`.

## 2026-09-30 — Live external closure and scale remediation

Authorization and isolation:

- the local git-ignored `config.json` supplied an OpenRouter key and Unpaywall
  contact email; no secret was printed or copied into an audit artifact;
- read-only preflight returned HTTP 200 from OpenRouter, NCBI PubMed, PMC, and
  Unpaywall, and all three configured extraction models were present;
- all acquisition, extraction, normalization, and mutation occurred in new
  stores under `dai/acceptance_runs/2026-09-30_simple_medium`; the frozen BigRed
  source manifest remained unchanged.

### EXT-010 live result

- Replayed the 17 historical missing-full-text Studies.
- Exactly six publisher-OA cases were identified: two direct PDFs with explicit
  open licenses and exact identity, two landing-page-only records, and two with
  ambiguous license metadata.
- Acquired the two permitted DOI PDFs plus one exact PMC article. Re-extraction
  produced 37 Claims: 36 verified, one unsupported, and zero technical verifier
  failures.
- Ten of the 17 remained closed access. Landing-only, ambiguous-license, closed,
  and denied files remained explicitly unresolved and were never promoted.

### EXT-004 root cause and safe remediation

- Live NCBI evidence showed that the historical resolver accepted
  `pubmed_pmc_refs` reference links. It therefore downloaded a cited PMC article
  rather than the PubMed record's own article.
- The resolver now requests `linkname=pubmed_pmc` and independently filters the
  returned link sets to that exact link name. A regression test uses the real
  reference-only response shape and confirms that it returns no article mapping.
- All 32 historical conflicts were reproduced; zero wrong candidates passed the
  identity gate. None of the 32 exact articles is automatically obtainable under
  the approved license and identity policy.
- The remediation run quarantined all 328 legacy Claims derived from those wrong
  documents. Each of the 32 affected Studies now links zero Claims, rather than
  retaining or synthesizing invalid findings. Store integrity passed.
- Two licensed publisher PDF URLs (Wiley and BMJ) consistently returned HTTP
  403, including with an ordinary browser user agent. HTTP 401/403 is now a
  terminal `access_denied` disposition instead of a retryable network failure.
  The final retry has zero transient full-text errors.

### VAL-NEW-001 closure

- Replaced per-field whole-file work-ledger rewrites with a flushed append-only
  JSONL journal. Complete lines replay after interruption; a torn last line is
  ignored and safely recomputed. Successful runs atomically compact the journal.
- Applied the same bounded persistence pattern to the semantic decision cache
  and run-local proposal pool after real scale testing exposed the same write
  amplification there.
- Kept one flushed journal handle per Normalize run/proposal pool and avoided a
  duplicate field-ledger append before proposal identity was known.
- The formerly stalled 199-Claim proposal stress run completed in 52.073 seconds
  with 2,707 ledger entries and 536 proposal records.
- A full 1,097-Claim real-label mapping run completed in 105.31 seconds with
  15,337 ledger entries, technical completion true, and no un-compacted journal.

### Final double-check

- external/scale audit: **13/13 checks passed**;
- acquisition/extraction targeted tests: **66 passed**;
- normalization resilience/governance targeted tests: **46 passed**;
- full suite: **880 passed, 1 skipped, 1 pre-existing deprecation warning** in
  39.14 seconds;
- `compileall` passed for source, tests, and acceptance scripts;
- `git diff --check` passed with only existing Windows line-ending notices.

No deployment, commit, push, vocabulary publication, or BigRed mutation was
performed. The remaining work is the explicitly deferred hard set: `EXT-001`,
`EXT-002`, and the semantic-reconciliation portion of `NOR-005/006/010`.

## EXT-001 hard-problem design and acceptance checklist

Status: **implemented and accepted on 2026-09-30; P1-P12 passed**.

### Evidence basis

The design uses TrialMind's uniquely identified full-text chunks and
source-linked extraction as the closest clinical-evidence precedent; Khan et
al.'s overlapping full-text chunks and independent-review/cross-critique
workflow as the boundary and review precedent; and *Lost in the Middle* as the
reason that nominally long context is not itself evidence of complete use of a
document. The implementation will adapt these patterns rather than copy a
paper-specific chunk size or model configuration.

- TrialMind: <https://www.nature.com/articles/s41746-025-01840-7>
- Khan et al.: <https://pubmed.ncbi.nlm.nih.gov/39836495/>
- Liu et al.: <https://aclanthology.org/2024.tacl-1.9/>

### Problems that must be overcome

Each item below is a defect/risk to eliminate, not merely an implementation
task. A row passes only when both the code evidence and its stated behavioral
test pass.

1. **EXT-001-P1 — silent prefix-only coverage.**
   `OpenRouterClaimExtractor`, the dual-extractor reconciliation judge, the
   single verifier, and the dual-verifier judge can each see only the first
   24,000 rendered characters. Removing one slice is insufficient.
   - Pass condition: no extraction, reconciliation, or verification path can
     silently substitute a document prefix for the full planned evidence set.
   - Behavioral proof: unique supported Claims placed near the beginning,
     middle, and end of a document longer than the former limit are all found
     and verifiable.

2. **EXT-001-P2 — structure-destroying segmentation.**
   The current rendered text is a flat sequence of titles, paragraphs, tables,
   and figure captions. Arbitrary character cuts can separate a heading from
   its content or split a table/result from its population and outcome context.
   - Pass condition: chunk construction prefers document sections and complete
     blocks; oversized blocks have an explicit bounded fallback; tables and
     figure captions remain identifiable; every chunk records its section and
     original block/character range.
   - Behavioral proof: a result paragraph and a table located after character
     24,000 remain intact enough to extract their intended Claims.

3. **EXT-001-P3 — boundary loss.**
   A population, intervention, outcome, estimate, and qualifier may straddle a
   chunk boundary.
   - Pass condition: chunks use a deterministic, bounded overlap or equivalent
     adjacent-context mechanism without creating coverage gaps.
   - Behavioral proof: a Claim deliberately spanning a boundary is recovered;
     overlap does not create two stored Claims.

4. **EXT-001-P4 — missing stable source anchors.**
   Current Claim provenance says `full-text`, while call artifacts reference the
   whole file hash; neither identifies the exact evidence location that produced
   a Claim.
   - Pass condition: every extracted draft and final Claim retains stable
     document hash, chunk ID, section/range, and one or more verbatim evidence
     spans. Anchors are validated against the exact persisted source version.
   - Behavioral proof: each accepted Claim can be resolved back to source text;
     a fabricated or stale quote is rejected or explicitly flagged.

5. **EXT-001-P5 — overlap duplicates and cross-chunk Claim fragmentation.**
   The same Claim may appear in an overlap, abstract, results prose, table, and
   discussion. Conversely, similar Claims may be different contrasts,
   populations, time points, analyses, or findings and must not be collapsed.
   - Pass condition: consolidation merges only genuinely equivalent drafts and
     unions their evidence/provenance; it preserves differing contrast-specific
     Claims under the current identity policy and quarantines unresolved
     conflicts instead of using last-write-wins.
   - Behavioral proof: exact/semantic duplicates collapse once, while a
     deliberately different comparator, estimate, or time point survives or is
     explicitly quarantined for review.

6. **EXT-001-P6 — incomplete dual-review reconciliation.**
   Both extractors may process chunks, yet the current judge still sees only the
   document prefix. A global judge may also lose the local evidence needed to
   adjudicate later chunks.
   - Pass condition: both reviewers receive the same frozen chunk plan and
     study/scope context; adjudication receives the relevant anchored evidence;
     reviewer or judge fallback preserves chunk provenance and flags uncertainty.
   - Behavioral proof: a disagreement about a late-document Claim is adjudicated
     using its late-document evidence, not the prefix.

7. **EXT-001-P7 — verifier coverage is not source-linked.**
   Each verifier currently rereads the first 24,000 characters regardless of
   where the Claim arose.
   - Pass condition: verification is driven by the Claim's evidence span plus
     sufficient local/adjacent context, with support for multiple source chunks
     when a Claim depends on more than one location.
   - Behavioral proof: a supported late Claim verifies; an altered late estimate
     mismatches; missing/unresolvable anchors cannot be reported as verified.

8. **EXT-001-P8 — partial chunk success can masquerade as study completion.**
   The present pipeline has one extractor success/failure per study. A naive
   loop could lose one chunk but still stamp `extracted_schema_version`, prune
   prior Claims, and mark the full text extracted.
   - Pass condition: a run-scoped ledger records every planned chunk and its
     terminal disposition; the completion gate requires all required chunks,
     reconciliation, source-anchor validation, and requested verification to
     finish. Failure leaves the study explicitly incomplete and does not replace
     a previously complete Claim set with a partial one.
   - Behavioral proof: inject one middle-chunk failure and confirm no completion
     stamp, no silent pruning, and a resumable/diagnosable incomplete result.

9. **EXT-001-P9 — study-level metadata can be lost or conflict across chunks.**
   `synthesis` and `transparency` are currently pulled from a draft list built by
   one whole-document call. Chunked extraction may return partial or conflicting
   study-level blocks.
   - Pass condition: study-level fields are deterministically accumulated,
     source-linked, and conflicts are surfaced rather than resolved by whichever
     chunk happens to appear first.
   - Behavioral proof: metadata split across two sections is retained; conflicting
     values produce review evidence rather than silent overwrite.

10. **EXT-001-P10 — audit artifacts do not describe full-document work.**
    Current artifacts provide one extractor input reference and one output per
    study, so they cannot show which chunks were attempted, omitted, retried, or
    used by a final Claim.
    - Pass condition: run artifacts contain the immutable chunk plan, per-call
      input references/output/attempt/latency/error, consolidation decisions,
      final Claim links, and coverage/completion summaries without storing API
      keys or unbounded copyrighted source copies.
    - Behavioral proof: all final Claims and all failed chunks can be traced from
      `result.json` through the ledger and call artifacts.

11. **EXT-001-P11 — rerun and backward-compatibility hazards.**
    Existing studies stamped at schema version 3 can be skipped even though
    their Claims were produced from prefixes. Re-extraction must also preserve
    human overlays and avoid stale/orphan Claim files.
    - Pass condition: the coverage change invalidates prefix-era extraction
      completion; a rerun preserves human adjudication by content identity,
      performs atomic Claim-set replacement only after the completion gate, and
      passes store-integrity checks.
    - Behavioral proof: a legacy extracted study is selected for re-extraction;
      an attached human verdict survives; no missing/orphan/cross-study Claim
      link remains.

12. **EXT-001-P12 — unbounded cost and pathological documents.**
    A malformed or extremely long article could create excessive chunks/calls,
    while a too-small cap could silently restore truncation.
    - Pass condition: explicit configurable chunk/call budgets fail closed to an
      incomplete state, never to prefix-only success; metrics report characters,
      blocks, chunks, calls, tokens where supplied, latency, and failures.
    - Behavioral proof: ordinary long articles complete; a configured budget
      exceedance is visible and blocks completion.

### Acceptance layers for the implementation round

1. **Static/code audit:** enumerate every former `_MAX_TEXT_CHARS` consumer and
   prove its replacement path; inspect schema migration, skip logic, atomic
   finalization, and audit artifacts.
2. **Deterministic automated tests:** cover beginning/middle/end Claims,
   boundary-spanning evidence, late tables, duplicate overlap, distinct
   contrasts/findings, stale quotes, chunk failure/resume, metadata conflict,
   budget exhaustion, legacy rerun, human-overlay retention, and store integrity.
3. **Corpus coverage audit:** generate chunk plans for all available real full
   texts and report character/block coverage, especially the 61 of 78 documents
   previously over 24,000 characters. This layer need not spend LLM tokens.
4. **Live end-to-end sentinel run:** use the configured OpenRouter connection on
   a small, declared set of real long documents selected to exercise late prose,
   tables, and multiple Claims. Inspect source anchors and reconciliation, not
   merely process exit status.
5. **Regression and double-check:** run targeted EXT-001 tests, the complete
   suite, compilation and diff checks; then independently re-read each P1-P12
   condition against produced evidence and report pass/fail/blocked. A failed or
   untested row prevents `EXT-001` from being called accepted.

The live sentinel run validates behavior without silently authorizing an
unbounded full-corpus paid re-extraction. Re-running every affected real study
is a separate operational execution decision after the implementation passes;
the system must nevertheless produce complete chunk plans for the entire local
corpus during this acceptance round.

### 2026-09-30 — EXT-001 implementation

- Added a deterministic structure-aware planner with configurable 12,000-character
  chunks, 1,200-character bounded overlap, a 64-chunk fail-closed budget, stable
  document/chunk hashes, section and block ranges, and explicit non-whitespace
  coverage accounting.
- Updated single and dual extractors so every planned chunk is processed. Both
  reviewers use the same plan and the reconciliation judge receives the exact
  local chunk rather than the first 24,000 characters.
- Added deterministic evidence minting. Model-returned provenance is discarded;
  only verbatim quotes that resolve against the persisted source can create a
  valid `EvidenceSpan` with document hash, chunk, section, and character offsets.
- Added conservative cross-chunk consolidation: equivalent drafts merge and
  union evidence, while the same identity with differing scientific content is
  retained and flagged instead of silently overwritten.
- Updated single and dual verification to use anchored evidence plus bounded
  local context. A stale hash, stale offset, or unresolvable long-document Claim
  terminates as `unsupported/source_not_found` without a model call.
- Added study-metadata aggregation with source-chunk references and explicit
  conflict flags for `synthesis` and `transparency` fields.
- Added immutable chunk-plan and per-call artifacts, source-evidence/token
  counters, and a completion gate. Extraction, requested verification, and
  human-overlay reattachment now all finish before authoritative Claim writes.
  Claim-set replacement is rollback-protected: an injected node-write failure
  restores the prior Study and every touched Claim file.
- Increased extraction schema version from 3 to 4 so prefix-era Studies are not
  skipped. Re-extraction reattaches human decisions by content identity, prunes
  superseded owned Claims, and runs store-integrity checks.
- Added the read-only corpus coverage audit and exposed chunk configuration in
  CLI/web construction and `config.example.json`.

### Acceptance evidence and corrective loop

The first live sentinel was intentionally treated as a scientific acceptance,
not as a process-exit check. It **failed**: a 24,690-character paper produced 15
Claims and 74 apparently valid spans, but two spans did not resolve and no Claim
was anchored after character 24,000. Root cause was that the reconciliation
judge could echo or rewrite incoming `_source_evidence`, and `anchor_draft`
trusted it. The fix discards all model-supplied provenance and deterministically
rebuilds spans from the exact source. A regression test now prevents recurrence.

The corrected live sentinel passed on real Study `s_81c3486ee9`:

- 35,646 rendered characters, four chunks, complete coverage;
- 50 final Claims, 247 valid spans, three invalid spans all explicitly flagged,
  zero Claims lacking a valid span, and zero unflagged invalid-span Claims;
- 31 Claims had evidence after the former 24,000-character boundary;
- the earliest Claim (evidence at character 1,354) and the latest Claim
  (character 35,405) both received terminal `verified/supported` dual-verifier
  verdicts;
- 215,878 extraction/reconciliation tokens and 16,065 verification tokens were
  recorded. This is bounded and observable but confirms that a full-corpus paid
  rerun should remain a separate explicit operational decision.

The read-only real-corpus audit passed:

- 92/92 available XML documents planned successfully; zero planning failures;
- 72 current documents exceeded 24,000 rendered characters (the historical
  report's 61/78 count described an earlier corpus snapshot); all 72 achieved
  complete coverage;
- 3,360,616 rendered characters became 337 bounded chunks;
- the largest document was 146,435 characters and 13 chunks.

Artifacts:

- `dai/acceptance_runs/2026-09-30_simple_medium/ext001_coverage_acceptance.json`
- `dai/acceptance_runs/2026-09-30_simple_medium/ext001_live_sentinel_acceptance.json`
- `dai/acceptance_runs/2026-09-30_simple_medium/run_ext001_live_sentinel.py`

### P1-P12 double-check

| Check | Verdict | Acceptance basis |
| --- | --- | --- |
| P1 prefix-only coverage | **Pass** | No remaining extraction/judge/verifier prefix slice; beginning/middle/end test and real late Claims passed. |
| P2 structure-preserving segmentation | **Pass** | Heading/paragraph/table/figure blocks, bounded oversized-block fallback, section/block/range manifest, and late-table test passed. |
| P3 boundary loss | **Pass** | Deterministic overlap recovered a population/result split across a boundary; consolidation prevented duplicate storage. |
| P4 stable source anchors | **Pass** | Exact document/chunk/offset spans resolve; fabricated, stale, and model-supplied anchors are rejected or flagged. |
| P5 duplicate/fragment consolidation | **Pass** | Equivalent drafts merge evidence; differing findings survive and are flagged as cross-chunk conflicts. |
| P6 dual-review reconciliation | **Pass** | A/B and judge operate per frozen chunk; live trace contains four A, four B, and four local judge calls. |
| P7 source-linked verification | **Pass** | Local anchored context verified evidence at characters 1,354 and 35,405; stale anchors fail deterministically. |
| P8 partial success/completion | **Pass** | Middle-chunk and later-verifier failure injection leave the old Claim set and schema stamp unchanged. |
| P9 study metadata | **Pass** | Split values aggregate, conflicts surface, and contributing chunk references persist on the Study. |
| P10 audit artifacts | **Pass** | Chunk plans, call traces, attempts, latency/errors, token use, final-node links, and coverage summaries are written without secrets. |
| P11 rerun/backward compatibility | **Pass** | Schema 4 forces legacy rerun; human correction survives; stale Claim is removed; rollback and store-integrity tests pass. |
| P12 cost/pathological documents | **Pass** | Configurable chunk budget fails before calls, real 92-document planning is bounded, and live token/call metrics are recorded. |

Final verification after the double-check corrections:

- focused EXT-001/extract persistence suite: **46 passed**;
- broader extractor/verifier focused suite: **74 passed** before the final
  rollback test was added; the final full suite below includes that test;
- final post-hardening complete suite: **894 passed, 1 skipped, 1 pre-existing
  Starlette/httpx deprecation warning** in 40.32 seconds;
- `compileall` and `git diff --check` passed (Windows line-ending notices only).

No full-corpus paid model rerun, deployment, commit, push, vocabulary publication,
or BigRed mutation was performed.

## Deferred operational TODO — EXT-001-COST-001

Status: **deferred until after the remaining hard-problem designs; must be
resolved before a paid full-corpus rerun**.

The real EXT-001 sentinel showed that technical boundedness is not the same as
cost efficiency. The successful four-chunk extraction/reconciliation portion
recorded approximately USD 1.06 before complete per-Claim production
verification; the current key reported USD 3.74204 for the current UTC week,
including the failed/successful sentinel cycle and other recent calls. Proposed
optimization work is to retain full-document coverage while adding deterministic
anchor/value checks, disagreement-only judging, post-deduplication verification,
batched Claim verification, and source/model/prompt-version caches. Acceptance
must measure both scientific equivalence and cost per Study/Claim. Do not run all
92 full texts through the paid pipeline before this TODO is reviewed.

## EXT-002 hard-problem initial design — Claim unit

Status: **design frozen by the user on 2026-09-30 after code review and targeted
literature review; frozen problem checklist, implementation, and acceptance have
not started**.

Current-state finding:

- extraction and reconciliation prompts still describe one Claim as
  `outcome × population`;
- stored `claim_id` and durable human-review `content_key` use study, outcome,
  population, intervention, and comparator;
- canonical questions already group by coded population, intervention,
  comparator, outcome, and study system;
- therefore storage and synthesis are contrast-specific, while model
  adjudication is instructed to merge at a broader grain. This can collapse
  distinct drug/comparator estimates before the safer storage layer sees them.

Initial proposal:

1. Store one lossless atomic child estimate per explicit contrast. A child owns
   the intervention, comparator, finding, evidence, estimand/analysis set, and
   other estimate qualifiers; no broad parent may own a single numeric effect.
2. Add a deterministic `outcome × population` parent/family per Study whose only
   purpose is organization, shared context, and explicit child membership.
3. Make user-selectable granularity a downstream view/policy, not an irreversible
   extraction choice: `contrast_specific` exposes children; `outcome_population`
   exposes the parent plus its contrast-specific children. Switching modes must
   not require re-extraction or discard a contrast.
4. Keep quantitative synthesis contrast-specific unless an explicit later
   compatibility rule says estimates are poolable. A broad parent is never
   permission to combine different drugs, comparators, time points, estimands,
   or analysis sets.
5. Align extractor, judge, consolidation, collision detection, review overlays,
   canonicalization, UI, and audit artifacts to the same parent/child semantics.

### Targeted literature review

The review deliberately used a small set of high-authority sources that answer
different parts of the design question rather than searching broadly for papers
that merely use the word `claim`.

1. **Cochrane Handbook, Chapters 6 and 9**
   ([Chapter 6](https://www.cochrane.org/authors/handbooks-and-manuals/handbook/current/chapter-06),
   [Chapter 9](https://www.cochrane.org/authors/handbooks-and-manuals/handbook/current/chapter-09)).
   The Handbook treats intervention/comparator, outcome domain and measure,
   time point, and effect estimate as distinct elements. It warns that repeated
   time points and multiple intervention groups can create unit-of-analysis
   errors or double-count shared participants. It also recognizes both
   contrast-based and arm-based extraction. This directly rules out treating
   every result with the same outcome and population as one interchangeable
   estimate.
2. **ICH E9(R1), Estimands and Sensitivity Analysis in Clinical Trials**
   ([official guideline](https://database.ich.org/sites/default/files/E9-R1_Step4_Guideline_2019_1203.pdf)).
   The guideline separates an `estimand` (the precisely defined treatment
   effect of interest), an `estimator` (the analysis method), and an `estimate`
   (the resulting numerical value). An estimand is defined by treatment and
   comparator, population, endpoint/variable, handling of intercurrent events,
   and the population-level summary measure. PICO alone is therefore not a
   complete scientific identity for a treatment-effect result.
3. **ClinicalTrials.gov Outcome Measures and Statistical Analyses data model**
   ([official results-preparation checklist](https://cdn.clinicaltrials.gov/documents/data-prep-checklist-om-sa.pdf)).
   This operational precedent separates an outcome measure and time frame,
   arm/group results, and one or more statistical analyses. Each analysis names
   the compared groups, estimation parameter, value/interval, and comparison
   direction. This supports retaining arm membership and an analysis-specific
   estimate rather than placing a single effect value on a broad outcome node.
4. **Schmidt et al., living systematic review of data-extraction automation**
   ([open-access article](https://pmc.ncbi.nlm.nih.gov/articles/PMC8361807/),
   doi:10.12688/f1000research.51117.3). The review reports a shift from isolated
   PICO entity extraction toward relation extraction, including distinction of
   intervention and control arms, while noting reproducibility weaknesses in
   quantitative reporting. This supports extracting linked result structures
   and retaining provenance rather than independently generated PICO strings.
5. **RWE applicability check.** A recent external-comparator methods paper
   ([Rippin and Sanz](https://pmc.ncbi.nlm.nih.gov/articles/PMC12443083/)) and
   the EMA reflection paper on non-interventional RWE
   ([EMA, 2024](https://www.ema.europa.eu/en/documents/scientific-guideline/reflection-paper-use-real-world-data-non-interventional-studies-generate-real-world-evidence_en.pdf))
   apply estimand/target-trial concepts to observational comparisons. This
   supports using the same structured identity outside RCTs, while allowing
   trial-specific attributes such as intercurrent-event strategy to be
   explicitly unknown or not applicable rather than invented.

### Literature-informed revision

The original lossless parent/child direction is retained, but a two-level model
would conflate the scientific question with the reported result. The revised
conceptual hierarchy is:

1. **`ClaimFamily` / `OutcomePopulationFamily`** — a Study-scoped,
   `outcome × population` navigation and review grouping. It may contain shared
   narrative context but owns no numerical effect and grants no pooling right.
2. **`Estimand`** — the target scientific contrast: intervention/treatment
   regimen, comparator, target population, endpoint/variable, time frame,
   population-level summary/effect measure, and intercurrent-event or causal
   contrast strategy when reported. Unknown attributes remain explicit; they
   are not silently equated.
3. **`Estimate`** — one observed quantitative or qualitative result for an
   estimand and analysis. It retains selected arm/group identifiers,
   comparison direction, analysis population, value/interval or qualitative
   finding, estimator/analysis method, time point, source evidence, and complete
   provenance. Multiple analyses may estimate the same estimand and therefore
   remain distinct Estimate records.

Implementation may preserve the public `Claim` name for compatibility, but a
stored Claim must behave as an atomic Estimate child. `ClaimFamily` is the broad
parent; it must never masquerade as a result-bearing Claim.

The user decision remains supported as a **view and downstream policy**:

- `contrast_specific` exposes Estimand/Estimate children directly;
- `outcome_population` exposes a family summary with all explicit children;
- switching views never changes extraction identity, deletes children, or
  causes re-extraction;
- formal quantitative synthesis uses only compatible atomic Estimates. Family
  membership alone is never sufficient for pooling.

At minimum, synthesis compatibility must explicitly consider normalized
population, treatment/regimen, comparator, endpoint/outcome measure, time frame,
summary/effect measure, causal/intercurrent-event strategy when applicable, and
study design/unit. The estimator or analysis method is Estimate metadata rather
than part of the estimand identity, so sensitivity and alternative analyses of
the same estimand can coexist. Multi-arm records must retain shared-arm and
analysis identifiers so downstream synthesis can detect dependence and avoid
double counting.

Migration should be additive and non-destructive: existing Claims become
provisional Estimate children; families are derived deterministically; current
P/I/C/O and estimand fields form provisional Estimands; missing time frame,
summary measure, comparison direction, or causal strategy is marked
`unknown/review_required`, not guessed. Later extraction can enrich these
records without changing historical provenance.

The next step is to convert this revised design into the frozen EXT-002 problem
and acceptance checklist. No EXT-002 production code, migration, paid model run,
deployment, commit, push, or BigRed mutation was performed during this
literature review.

## NOR-005/006/010 hard-problem design — semantic vocabulary reconciliation

Status: **design frozen by the user on 2026-09-30 after code/corpus review and
targeted literature review; implementation and acceptance have not started**.

### Current-state evidence and corrected scope

The historical signal was 279 entries added during one traversal, growing the
six dimension files from 294 to 573 entries. Inspection of the preserved BigRed
snapshot shows that the semantic-governance population is larger than those 279
new entries:

| Dimension | Clean baseline | BigRed snapshot | Added | Snapshot provisional |
| --- | ---: | ---: | ---: | ---: |
| comparators | 15 | 26 | 11 | 22 |
| confounders | 61 | 147 | 86 | 133 |
| data_sources | 22 | 41 | 19 | 28 |
| interventions | 20 | 40 | 20 | 36 |
| outcomes | 126 | 230 | 104 | 227 |
| populations | 50 | 89 | 39 | 85 |
| **Total** | **294** | **573** | **279** | **531** |

Only 42 snapshot entries are marked `validated`; 531 are `provisional`. The
hard-problem reconciliation universe must therefore include all 531 provisional
entries, while preserving their different origins. The 279 BigRed additions
must be imported into a review candidate pool, not copied into the clean active
vocabulary. The 252 legacy baseline provisional entries lack the newer proposal-
pool provenance and must be marked `legacy_provenance_unknown`, never silently
upgraded to validated.

Representative observed defects confirm that one global similarity/clustering
threshold would be unsafe:

- `M-protein level >=15 g/L` appears under interventions and the corresponding
  low level appears under comparators, although these are measured/exposure
  strata rather than treatment concepts;
- individual article references appear as `data_sources`, although a reusable
  data-source concept should denote a database, registry, EHR system, or other
  source asset;
- outcome entries such as breast-cancer incidence in a BMI stratum mix an
  endpoint with a population/analysis subgroup;
- combination and triple therapies are represented as opaque entries even
  though their component treatments are reusable concepts;
- exact cross-dimension labels include semaglutide and tirzepatide in both
  intervention and comparator, and hypoglycemia in both outcome and confounder.

The final examples expose an important distinction: a PICO dimension is an
**occurrence role**, not always an intrinsic semantic type. The same drug can
legitimately be the intervention in one Claim and comparator in another; the
same disorder can be an outcome, eligibility condition, or adjusted covariate.
Cross-dimension reuse is therefore not automatically an error. A system that
stores a separate semantic concept per role creates avoidable duplicates, while
a system that assigns one permanent role to every concept rejects valid uses.

### Targeted literature review

The selected sources cover vocabulary construction, compositional concepts,
role/context separation, mapping relations and provenance, biomedical domain
constraints, and empirical validation.

1. **ANSI/NISO Z39.19 controlled-vocabulary guidance**
   ([standard](https://www.anzsi.org/wp-content/uploads/2019/05/z39-19-2005r2010.pdf)).
   It treats a controlled-vocabulary term as representing one concept but does
   not require every multiword expression to be split. Compound terms should be
   retained when splitting loses or changes meaning and split when consistent
   focus/modifier or coordination rules allow independent concepts. This rules
   out both blanket `and`-splitting and blanket acceptance of every long phrase.
2. **SNOMED CT concept model and postcoordination guidance**
   ([concept-model guidance](https://docs.snomed.org/snomed-ct-practical-guides/snomed-ct-postcoordination-guide/snomed-ct-expressions/concept-model-and-editorial-guidance),
   [pre- versus postcoordination](https://docs.snomed.org/snomed-ct-practical-guides/snomed-ct-postcoordination-guide/snomed-ct-expressions/precoordination-and-postcoordination)).
   Complex clinical meanings may be represented as governed compositions of
   existing concepts rather than a new opaque code for every combination.
   Domain, range, cardinality, and grouping constraints are machine-checkable,
   but authoring still requires clinical/informatics review and validation.
3. **HL7 FHIR terminology model**
   ([CodeSystem/ValueSet distinction](https://hl7.org/fhir/R5/terminologies.html),
   [ValueSet](https://hl7.org/fhir/R5/valueset.html)). A code system defines
   concepts and their meanings; a value set selects codes that are usable in a
   particular context. This is a direct precedent for one canonical concept
   registry plus role-specific PICO value sets/bindings, rather than duplicating
   semantically identical concepts across six files.
4. **W3C SKOS, HL7 FHIR ConceptMap, and SSSOM mapping model**
   ([SKOS](https://www.w3.org/TR/skos-reference/),
   [FHIR ConceptMap](https://hl7.org/fhir/R5/conceptmap.html),
   [SSSOM](https://mapping-commons.github.io/sssom/1.0/)). These standards
   distinguish exact/equivalent, close, broader, narrower, related, and no-map
   relationships; mappings are directional and context-dependent. SSSOM adds
   mapping justification, author/tool, confidence, version, and provenance.
   This supports relation classification rather than transitive clustering of
   every similar pair.
5. **OMOP vocabulary conventions**
   ([OHDSI conventions](https://ohdsi.github.io/CommonDataModel/dataModelConventions.html)).
   Standard concepts, source concepts, domains, relationships, validity dates,
   and one-to-many mappings are stored separately. The conventions support
   explicit domain checking and migration relationships rather than rewriting
   historical source values or assuming every mapping is one-to-one.
6. **Empirical concept-mapping validation.** A 2025 clinical-trial-to-OMOP
   evaluation
   ([Lee et al.](https://pmc.ncbi.nlm.nih.gov/articles/PMC12530336/)) reported
   modest top-choice concept-mapping accuracy and identified wrong-domain
   assignment as a major hallucination type; two clinical experts established
   the reference mapping. A multi-ontology precision study
   ([Boguslav et al.](https://pmc.ncbi.nlm.nih.gov/articles/PMC5730334/)) found
   that precision-improving methods varied by ontology. These results argue
   against an unvalidated universal embedding/LLM threshold and against
   automatic publication based only on model confidence.

### Literature-informed initial design

#### 1. Separate semantic concepts from PICO occurrence roles

Introduce a versioned canonical **Concept Registry** and role-specific
**Dimension Value Sets**:

- a Concept owns stable ID, preferred label, definition, synonyms, external
  identifiers, semantic type, lifecycle status, provenance, and semantic
  relationships;
- a dimension binding says that the Concept is allowed or observed in one or
  more of `population`, `intervention`, `comparator`, `outcome`, `confounder`,
  and `data_source`, with justification and review status;
- intervention and comparator may deliberately share the same treatment
  Concept; conditions and measurements may have multiple legitimate roles;
- the existing six JSON vocabularies remain compatibility projections/value
  sets during migration, not six independent sources of semantic truth;
- a suspected wrong-dimension occurrence is quarantined or rebound without
  inventing a second Concept or globally forbidding the concept in its original
  role.

#### 2. Preserve source expressions and model compositions explicitly

Every occurrence retains the exact extracted label and evidence. Reconciliation
may represent it as:

- one canonical Concept;
- a governed composition of Concepts with an explicit operator/relationship;
- a canonical Concept plus structured qualifiers; or
- unresolved, with no forced code.

Dimension templates guide decomposition:

- **population:** reusable disorder/demographic/eligibility concepts plus age,
  BMI, disease, date, and other cohort qualifiers; do not mint a new global
  population concept for every conjunction;
- **intervention/comparator:** treatment/exposure concepts plus regimen, dose,
  duration, combination components, and comparison role; a named combination
  may remain precoordinated when it is an established clinical concept;
- **outcome:** endpoint/measure Concept separated from time frame, subgroup,
  measure/statistic, and analysis qualifiers; named validated composite outcomes
  retain an explicit component list;
- **confounder:** individual reusable covariates, except an established score or
  index that is itself a defined Concept;
- **data source:** persistent database/registry/EHR/network concepts; citations
  to individual studies remain provenance, not vocabulary concepts.

No delimiter-only rule may split a term. A proposed decomposition preserves the
original phrase, operator (`AND`, `OR`, regimen/attribute), component order where
meaningful, and evidence. Ambiguous decompositions abstain.

#### 3. Replace unsafe clustering with candidate generation plus typed decisions

Automated lexical, ontology, and embedding methods generate a bounded top-k
candidate set; they do not directly merge records. Each proposal-to-concept or
proposal-to-proposal comparison receives one explicit decision:

- `exact_equivalent`;
- `close_match_not_interchangeable`;
- `source_narrower_than_target`;
- `source_broader_than_target`;
- `related_not_equivalent`;
- `composite_of` / `has_components`;
- `wrong_role` with proposed role(s);
- `distinct`;
- `insufficient_evidence`.

Only `exact_equivalent` may collapse to one canonical Concept. Broader, narrower,
related, and composite decisions create edges or structured expressions, not
synonyms. Pairwise decisions are not converted into transitive clusters unless
all required equivalence edges and consistency constraints hold. Conflicting
paths quarantine the component rather than applying union-find blindly.

#### 4. Use a conservative decision ladder and retain human authority

The decision ladder is:

1. deterministic exact/conservative-alias identity;
2. verified external-identifier equivalence within compatible semantic type;
3. ontology/hierarchy and lexical/embedding candidate retrieval;
4. structured dual semantic review using definitions, all observed contexts,
   external mappings, and candidate relations;
5. human review for publication-changing decisions.

Deterministic identity and an unambiguous, verified same external identifier may
be auto-reused. Embedding similarity, an LLM agreement, or provider confidence
alone may recommend but may not publish a merge, split, synonym, role change, or
deprecation. Automation must be able to abstain. Existing `validated` entries
are protected anchors but remain auditable; provisional entries do not become
authoritative merely because they predate the proposal pool.

#### 5. Make reconciliation a versioned mapping graph, not destructive cleanup

Every release retains source and target concept/version, typed relation,
direction, justification, evidence, author/tool/model/prompt identity,
confidence/calibration version, review decision, and timestamps. Vocabulary
changes produce explicit lifecycle events such as:

- `merged_into` / exact one-to-one replacement;
- `split_into` one-to-many candidates;
- `reclassified_role`;
- `deprecated_no_replacement`;
- `unchanged`.

Historical Claims retain their original code and vocabulary version. Resolution
adds the current concept/binding and mapping-release reference. Exact reviewed
one-to-one replacements may migrate automatically; one-to-many splits,
broader/narrower changes, composite decompositions, and wrong-role corrections
must be re-evaluated per occurrence because context determines the correct
target. Rollback switches the active manifest without erasing mapping history.

#### 6. Calibrate against a human reference before enabling semantic automation

Create a stratified reference set from all 531 provisional entries and their
real Claim occurrences, oversampling cross-dimension reuse, composites, near
duplicates, ontology conflicts, and sparse/ambiguous cases. Two reviewers make
independent relation, composition, and role decisions; disagreements are
adjudicated and preserved. Evaluation is separated into:

- candidate `Recall@k`;
- exact-equivalence precision, recall, and F1 by dimension/semantic type;
- wrong-role and composite/atomic classification metrics;
- abstention/coverage and error severity;
- calibration curves and threshold results by decision type and dimension;
- migration integrity and downstream grouping changes.

No universal numeric threshold is frozen in advance. Thresholds are learned and
reported separately by action and dimension from the human reference. Until an
auto-action demonstrates a predeclared high-precision operating point with an
adequate confidence interval, it remains recommendation-only. Scientific
acceptance and software acceptance are reported separately; passing unit tests
cannot substitute for reference-set performance.

### Frozen design decisions

The user approved all six decisions below on 2026-09-30. They are the
implementation contract and may not be silently relaxed during coding.

1. Adopt a canonical Concept Registry plus role-specific Dimension Value Sets,
   keeping the six current files as compatibility projections during migration.
2. Govern all 531 provisional entries, not only the 279 run additions, while
   preserving origin and treating missing legacy provenance explicitly.
3. Use typed pairwise relations and structured composition; do not use one
   similarity threshold plus transitive clustering as the semantic authority.
4. Permit only deterministic/verified identity to auto-reuse initially;
   embedding and LLM results remain candidates until calibrated against the
   human reference, and no semantic publication occurs without the review gate.
5. Migrate through a versioned, reversible mapping graph; never overwrite
   historical Claim codes or silently force one-to-many mappings.
6. Require a stratified dual-human reference set before claiming the semantic
   reconciliation problem scientifically accepted. Implementation can be
   software-accepted earlier but must remain publication-disabled.

No reconciliation code, vocabulary mutation/publication, paid provider call,
BigRed access, production run, commit, push, or deployment was performed during
this design and literature-review step.

## Frozen problem-led acceptance checklist — EXT-002 Claim unit

Status: **approved and frozen by the user before implementation on 2026-09-30**.
Each item describes a failure that must be shown absent. Creating the three model
classes or rendering a parent/child UI does not by itself pass this work package.

1. **E2-01 — Extraction, reconciliation, storage, and synthesis still use
   different Claim grains.** The current prompt says `outcome × population`,
   while stored identity and rollup include intervention and comparator.
   **Impact:** distinct contrasts can be collapsed before safe persistence or
   split unpredictably later. **Pass evidence:** one versioned unit contract is
   used by extractor, judge, persistence, review, canonicalization, export, and
   UI; a case with the same outcome/population but two different contrasts
   retains both atomic Estimate children after reconciliation and reload.
2. **E2-02 — A broad ClaimFamily can masquerade as a result-bearing Claim.**
   **Impact:** one HR/OR/finding may be incorrectly presented as applying to all
   contrasts in a family. **Pass evidence:** family validation/schema prevents
   ownership of a numerical or qualitative finding; all result values and
   evidence live on Estimate children, and family summaries enumerate their
   contributing children explicitly.
3. **E2-03 — Estimand, estimator, and estimate remain conflated.** **Impact:** a
   sensitivity analysis can overwrite the primary result, or two analyses of
   the same scientific question can be mistaken for different questions.
   **Pass evidence:** Estimand and Estimate have separate stable identities;
   multiple primary/sensitivity/adjusted analyses can coexist under one
   Estimand with independent analysis-method metadata and provenance.
4. **E2-04 — Scientific identity omits a contrast-defining attribute.** At
   minimum intervention/regimen, comparator, population, endpoint/measure,
   time frame, population summary/effect measure, and applicable causal or
   intercurrent-event strategy must be representable. **Impact:** semantically
   different targets can collide. **Pass evidence:** changing any material
   attribute preserves or creates a distinct Estimand as policy specifies;
   non-identifying estimator metadata creates a distinct Estimate without
   spuriously changing the Estimand.
5. **E2-05 — Multiple outcome measures or time points are silently merged.**
   **Impact:** a 6-month result, 12-month result, and different instrument can
   become one last-write-wins result. **Pass evidence:** bounded examples retain
   all measures/time points as distinct Estimates or Estimands according to the
   frozen identity policy; no deduplication is based only on matching broad
   outcome/population labels.
6. **E2-06 — Multi-arm membership, shared comparators, or comparison direction
   is lost.** **Impact:** synthesis can double-count a shared control or invert
   an effect. **Pass evidence:** selected arm/group IDs, shared-arm identity,
   analysis ID, and A-vs-B direction survive extraction, migration, export, and
   reload; a three-arm negative test is rejected by a naive independence/pooling
   path and remains available to a dependency-aware method.
7. **E2-07 — User-selectable granularity changes scientific storage.**
   **Impact:** switching from `contrast_specific` to `outcome_population` could
   discard children, cause re-extraction, or create a second incompatible data
   set. **Pass evidence:** both views read the identical stored child set; view
   switching leaves persisted scientific nodes and their hashes unchanged and
   produces deterministic family membership.
8. **E2-08 — Family membership is treated as permission to synthesize.**
   **Impact:** different drugs, comparators, time points, measures, analysis
   populations, or causal targets can be pooled. **Pass evidence:** a separate
   compatibility gate examines the frozen attributes; family-only matches fail
   closed with explicit reasons, while a compatible set passes. UI, CLI, API,
   refresh, and direct-call routes enforce the same gate.
9. **E2-09 — Missing or unknown attributes are treated as equal.** **Impact:**
   two under-specified results can be merged simply because both have nulls.
   **Pass evidence:** `unknown`, `not_applicable`, and known values are distinct;
   unknown material attributes block automatic equivalence/pooling and route to
   review rather than matching another unknown by default.
10. **E2-10 — Human review overlays attach to the wrong level or cascade without
    authority.** **Impact:** approving a family can approve every numerical child,
    or correcting one estimate can change the scientific question. **Pass
    evidence:** overlays declare Family, Estimand, or Estimate scope and bind to
    stable content identity; family approval never blanket-approves children;
    migration preserves valid overlays and quarantines ambiguous bindings.
11. **E2-11 — Evidence and call provenance are lost between hierarchy levels.**
    **Impact:** users cannot trace a child estimate back to source text or explain
    how a family summary was formed. **Pass evidence:** every Estimate retains
    evidence spans, source/document identity, extraction and verification call
    artifacts, and parent links; derived family/estimand records expose complete
    child membership and derivation provenance without copying unsupported
    evidence upward.
12. **E2-12 — Claim relevance, verification, or completeness is evaluated only
    at the family level.** **Impact:** one out-of-scope or technically incomplete
    child can enter synthesis because another sibling passed. **Pass evidence:**
    relevance, content assessment, verification, and synthesis eligibility are
    enforced per atomic Estimate; family status is a transparent aggregation of
    child dispositions and cannot make an ineligible child eligible.
13. **E2-13 — Legacy migration overwrites history, loses records, or changes on
    repetition.** **Impact:** existing Claims, review decisions, or result counts
    become unrecoverable. **Pass evidence:** migration runs first on a copy,
    retains original Claim JSON/version and provenance, creates deterministic
    Family/Estimand/Estimate identities, records unresolved fields explicitly,
    is idempotent on a second run, and has a manifest-level rollback path.
14. **E2-14 — Backward compatibility hides semantic loss.** **Impact:** old API
    or UI consumers may read only one child or serialize a parent as an old Claim
    without warning. **Pass evidence:** compatibility adapters are versioned and
    tested; every old Claim remains addressable; lossy legacy projections are
    either prohibited or explicitly marked with child counts and limitations.
15. **E2-15 — Downstream surfaces disagree after the schema change.** **Impact:**
    CLI, web, dashboard, canonical questions, export, and audit reports may show
    different counts or selections. **Pass evidence:** cross-surface contract
    tests reconcile node counts, memberships, eligibility, and exclusions to one
    run manifest; store-integrity checks report no orphan or cyclic hierarchy
    links.
16. **E2-16 — Only happy-path synthetic cases are tested.** **Impact:** the
    design can pass while failing on the corpus patterns that motivated it.
    **Pass evidence:** the combined acceptance fixture includes, at minimum:
    same outcome/population with different intervention/comparator; same
    contrast with multiple time points/measures; primary plus sensitivity
    analyses; a three-arm shared control; qualitative and incomplete findings;
    missing estimand attributes; protocol-relevance differences among siblings;
    ID collision/reload; and representative legacy Claims from the preserved
    BigRed snapshot.

### EXT-002 closure rule

`EXT-002 passed` requires E2-01 through E2-16, the focused and full regression
suites, a read-only/copy migration of the real snapshot with exact count and
integrity reconciliation, and an independent post-fix double-check against this
same list. Local synthetic success alone must be labeled as such. No destructive
source-store migration, deployment, paid full-corpus extraction, or BigRed
mutation is necessary for acceptance.

## Frozen problem-led acceptance checklist — NOR-005/006/010 semantic reconciliation

Status: **approved and frozen by the user before implementation on 2026-09-30**.
This checklist covers the deferred semantic layer; the previously accepted
proposal-pool, frozen-vocabulary, cache, and atomic-publication foundation
remains a prerequisite and must not regress.

1. **N5-01 — Reconciliation silently limits itself to the 279 run additions.**
   **Impact:** 252 legacy provisional baseline entries escape review and can be
   treated as trusted anchors. **Pass evidence:** the inventory reconciles all
   531 provisional snapshot entries, distinguishes the 279 run additions from
   252 legacy provisional entries, preserves 42 validated entries separately,
   and records `legacy_provenance_unknown` where provenance cannot be recovered.
2. **N5-02 — Semantic concept identity is still conflated with PICO occurrence
   role.** **Impact:** semaglutide is duplicated for intervention/comparator or
   a valid multi-role use is falsely rejected. **Pass evidence:** one canonical
   Concept may have reviewed bindings to multiple Dimension Value Sets; every
   Claim occurrence retains its own role; cross-role same-concept reuse is
   accepted while same-label/different-meaning cases remain distinct.
3. **N5-03 — The six compatibility vocabularies remain independent semantic
   authorities.** **Impact:** edits can diverge and cross-dimension duplicates
   can carry conflicting definitions. **Pass evidence:** one versioned Concept
   Registry is authoritative; dimension files are deterministic projections or
   bindings; projection regeneration is byte-stable and conflicts fail closed.
4. **N5-04 — Candidate retrieval is allowed to make the final semantic decision.**
   **Impact:** top embedding/lexical/ontology similarity becomes an unreviewed
   merge. **Pass evidence:** exact, ontology, lexical, and embedding stages emit
   bounded candidates with scores/evidence only; a separate typed decision and
   review state is required before any semantic change or publication.
5. **N5-05 — Reconciliation still reduces every pair to same/different.**
   **Impact:** broader, narrower, related, composite, and context-dependent
   mappings are converted into false synonyms. **Pass evidence:** every reviewed
   comparison has exactly one allowed relation—exact equivalent, close but not
   interchangeable, broader, narrower, related, composite, wrong role,
   distinct, or insufficient evidence—with direction where applicable.
6. **N5-06 — Pairwise similarity is converted into an unsafe transitive cluster.**
   **Impact:** A≈B and B≈C can merge A with C despite different meanings.
   **Pass evidence:** only exact-equivalence components meeting consistency,
   dimension-binding, definition, and external-ID constraints can collapse;
   close/broader/narrower/related edges never drive union; a contradictory
   triangle is quarantined and all original decisions remain visible.
7. **N5-07 — Atomicity is decided by punctuation or token count.** **Impact:**
   meaningful named composites are split, while accidental lists become opaque
   concepts. **Pass evidence:** dimension-specific templates evaluate focus,
   modifier, operator, established concept status, and information loss; `and`,
   `or`, comma, slash, or string length alone never determines atomicity.
8. **N5-08 — Decomposition discards the original clinical meaning.** **Impact:**
   AND/OR logic, regimen structure, threshold direction, or validated composite
   outcome membership is lost. **Pass evidence:** every composition preserves
   original label/evidence, explicit operator/relationship, components,
   qualifiers, and review status; ambiguous decomposition abstains; round-trip
   display reconstructs meaning without inventing conjunctions.
9. **N5-09 — Context qualifiers continue to create global vocabulary concepts.**
   **Impact:** entries such as breast-cancer incidence in BMI 30–39 and BMI >=40
   fragment one outcome into subgroup-specific codes. **Pass evidence:** real
   examples map to one breast-cancer-incidence Concept while BMI strata remain
   population/analysis qualifiers and the two Estimate values remain distinct;
   time frame, dose, route, duration, subgroup, and statistic follow their
   dimension templates rather than inflating global concepts.
10. **N5-10 — Wrong-role judgment ignores the occurrence context.** **Impact:**
    a drug valid in both intervention and comparator is globally reclassified,
    or an M-protein threshold remains a treatment concept because of its field
    path. **Pass evidence:** role decisions examine source evidence, Claim frame,
    comparison semantics, and semantic type; the real semaglutide, hypoglycemia,
    M-protein-threshold, and individual-study-as-data-source cases produce
    explicit, reviewable outcomes without deleting their Claims.
11. **N5-11 — External ontology IDs are treated as infallible or simple
    one-to-one equivalence.** **Impact:** a wrong crosswalk or broader ontology
    term can force a merge. **Pass evidence:** external system/version, mapping
    direction, semantic type/domain, relation, and provenance are retained;
    one-to-many and conflicting mappings remain explicit; only verified exact
    identity qualifies for initial automatic reuse.
12. **N5-12 — Model confidence or reviewer agreement becomes automatic
    publication authority.** **Impact:** two correlated models can publish the
    same wrong merge or split. **Pass evidence:** LLM/embedding output is
    recommendation-only until separately calibrated; every semantic-changing
    publication requires the frozen review gate; abstention is a valid terminal
    recommendation state and leaves the active vocabulary unchanged.
13. **N5-13 — Mapping decisions lack reproducible provenance.** **Impact:** a
    future reviewer cannot explain or reproduce a merge, role change, or
    deprecation. **Pass evidence:** each relation records source/target and
    vocabulary versions, labels/definitions, occurrence evidence, candidate
    method/scores, external IDs, tool/model/prompt/policy versions, justification,
    human decision, timestamps, and links to all affected proposal/Claim IDs.
14. **N5-14 — Version migration destructively rewrites historical Claim codes.**
    **Impact:** audit history and rollback are lost. **Pass evidence:** Claims
    retain original code and source vocabulary version; current resolution adds
    target concept/binding and mapping-release reference; rollback restores the
    prior active manifest without deleting mapping or decision history.
15. **N5-15 — One-to-many splits or role corrections migrate all occurrences
    blindly.** **Impact:** context-dependent Claims receive the wrong target.
    **Pass evidence:** reviewed exact one-to-one replacements may migrate
    deterministically; split, broader/narrower, composite, and wrong-role changes
    are resolved per occurrence or remain review-required. Tests prove no first-
    target-wins behavior.
16. **N5-16 — Reconciliation leaves orphan, dangling, or contradictory graph
    state.** **Impact:** Claims or dimension bindings point to missing/deprecated
    concepts, or exact and broader relations coexist inconsistently. **Pass
    evidence:** pre-activation integrity checks cover Concept IDs, bindings,
    mappings, inverse/directional relations, composition components, Claim
    resolutions, lifecycle states, and contradictions; simulated activation
    failure leaves the previous release coherent.
17. **N5-17 — Automation is validated against itself or one unstratified
    convenience sample.** **Impact:** reported accuracy is circular and hides
    hard dimensions/cases. **Pass evidence:** a frozen stratified sample is drawn
    from the 531 provisional entries and real occurrences; two independent human
    reviewers plus adjudication provide the reference; model outputs are hidden
    when initial reference judgments are made; disagreements are retained.
18. **N5-18 — One global threshold is declared safe without calibration.**
    **Impact:** a threshold suitable for drugs may fail for outcomes, data
    sources, or composites. **Pass evidence:** candidate Recall@k, relation-
    specific precision/recall/F1, wrong-role and atomicity metrics, coverage/
    abstention, error severity, and confidence intervals are reported by
    dimension and action; thresholds are versioned and action-specific, with no
    automatic semantic action enabled until its predeclared precision criterion
    is demonstrated.
19. **N5-19 — Semantic reconciliation changes downstream grouping without an
    auditable impact report.** **Impact:** Canonical Questions or synthesis sets
    can change silently. **Pass evidence:** before/after reports enumerate every
    concept, Claim, canonical group, inclusion/exclusion, merge, split, and
    unresolved change; counts reconcile to the mapping graph and no synthesis is
    run implicitly as part of vocabulary publication.
20. **N5-20 — The system cannot remain safely useful before scientific
    calibration is complete.** **Impact:** lack of a human reference either
    blocks all engineering progress or tempts an unsafe automatic release.
    **Pass evidence:** candidate generation, review packages, graph storage,
    migration dry-run, integrity checks, and recommendation metrics work with
    semantic publication disabled; UI/CLI clearly label this mode and cannot
    bypass it without an explicitly versioned, accepted calibration policy.

### NOR-005/006/010 closure and staged acceptance rule

There are two separately reported verdicts:

1. **Software acceptance** requires N5-01 through N5-16 and N5-19 through N5-20,
   preservation of every previously accepted C4/VPF behavior, focused and full
   regression suites, a no-publication real-snapshot dry run, exact integrity
   reconciliation, and an independent post-fix double-check.
2. **Scientific automation acceptance** additionally requires N5-17 and N5-18
   using the frozen dual-human reference set. Until that evidence exists, the
   correct accepted operating state is recommendation-only with semantic
   publication disabled; it must not be described as validated automatic
   reconciliation.

The historical BigRed snapshot and clean local vocabulary must remain unchanged
during acceptance. No paid full-corpus model run, active vocabulary publication,
destructive Claim migration, deployment, or BigRed mutation is required.

## Frozen execution and acceptance protocol for EXT-002 plus NOR-005/006/010

The user approved an integrated-only formal acceptance protocol on 2026-09-30.
The two implementations remain separately traceable to E2 and N5 checkpoints,
but neither receives an interim formal pass/fail verdict. The execution order is
EXT-002 schema/identity/migration and downstream contract first, followed by the
NOR semantic registry/binding/reconciliation layer, because normalization must
target the final atomic Estimate structure.

Focused unit and integration tests must run continuously during implementation;
this protocol does not defer ordinary defect detection until the end. After both
implementations are complete, one combined acceptance run must:

1. evaluate every E2-01 through E2-16 checkpoint;
2. evaluate N5 software checkpoints and clearly separate any scientific-
   automation evidence still requiring the dual-human reference set;
3. migrate a copy of representative legacy/BigRed snapshot data through the
   Claim hierarchy and semantic registry together;
4. normalize atomic Estimate facets, preserve role bindings/qualifiers, and run
   compatibility-gated canonicalization without silent loss, merge, or orphan;
5. reconcile all counts and before/after changes across store, mapping graph,
   canonical questions, audit artifacts, CLI/API/UI-compatible projections, and
   rollback manifests;
6. run the full regression suite and compile/static integrity checks; and
7. perform an independent post-fix double-check against both frozen lists before
   reporting the final verdict.

Only a design-breaking conflict, destructive-migration risk, unexpected paid
full-corpus requirement, active-vocabulary publication request, or BigRed
mutation requirement pauses execution for user input. An ordinary failed test is
fixed and rerun within the same integrated work cycle.

## Phase 6 — Integrated implementation and acceptance (2026-10-01)

Status: **EXT-002 passed; NOR semantic software acceptance passed; scientific
automation acceptance remains deliberately pending.** The latter requires the
previously frozen dual-human reference and calibration work and therefore keeps
semantic publication disabled. No paid provider call, BigRed mutation, source
snapshot write, active-vocabulary publication, commit, push, or deployment was
performed.

### Implemented contract

- Added the explicit `ClaimFamily -> EstimandNode -> Claim-as-atomic-Estimate`
  hierarchy. Family nodes cannot contain findings; every Estimate carries stable
  parent links, analysis/arm/shared-control/direction/time/measure attributes,
  review identities, evidence, verification, relevance, and content assessment.
- Changed extractor and judge contracts from `outcome × population` claims to
  atomic contrast/time/analysis-specific estimates. Chunk consolidation now
  includes analysis, arm, direction, population, time, and measure identity and
  therefore cannot merge on broad outcome/population labels alone.
- Added a conservative compatibility gate and per-CanonicalQuestion
  `quantitative_groups`. CanonicalQuestion remains the user-facing PICO
  navigation grain, but numerical consumers cannot pool across compatibility
  groups. Unknown required attributes fail closed; shared-control sets reject a
  naive independence path and require a dependency-aware method.
- Added read-only `contrast_specific` and `outcome_population` projections to
  the CLI and web API. Switching view never changes stored children. Review,
  dashboard, and canonical payloads expose hierarchy IDs and compatibility
  groups.
- Added Family, Estimand, and Estimate review scopes. Estimate decisions are
  most specific; family/estimand approval never cascades to numerical children;
  legacy `content_key` overlays remain a fallback. Human correction recomputes
  scientific hierarchy IDs while preserving the issued review key.
- Added copy-only, idempotent legacy migration with original Claim hashes,
  unresolved-attribute inventory, derived membership nodes, integrity checks,
  and an explicit rollback instruction to discard the output and reuse the
  untouched source store.
- Added a versioned Concept Registry, role-specific Dimension Bindings, typed
  relations (`exact`, `close`, `broader`, `narrower`, `related`, `composite`,
  `wrong_role`, `distinct`, `insufficient_information`), structured composition,
  context-qualifier templates, deterministic compatibility projections, graph
  integrity checks, occurrence-level dry-run mapping, before/after impact
  accounting, and a recommendation-only review package.
- Cross-dimension occurrence is no longer itself a collision: one reviewed
  Concept may bind to intervention and comparator. Same wording without verified
  identity remains separate and review-pending. Ontology, lexical, embedding,
  and LLM results are candidate evidence only; no similarity threshold or
  transitive close/broader/related edge can publish or union concepts.
- Added a deterministic stratified, model-hidden dual-reviewer reference packet
  and dimension/relation calibration reporting scaffold. It cannot enable
  publication; action-specific acceptance remains a future human decision.

### Final real-snapshot acceptance

The final run used the preserved BigRed snapshot as read-only input and wrote a
new copy/report under `dai/hard_problem_acceptance_20261001_v3`. The
authoritative report is `integrated-report.json`; the semantic review artifact
is `semantic-reconciliation-review.json`.

| Check | Final evidence |
| --- | --- |
| Source safety | All source Claim and six vocabulary file hashes were identical before/after. |
| Claim preservation | 1,097 / 1,097 legacy Claims retained; zero hierarchy integrity failures. |
| Hierarchy | 885 Families, 1,097 Estimands, 1,097 atomic Estimates. |
| Legacy uncertainty | All 1,097 legacy Claims explicitly marked review-required for missing new material attributes; no null-null equivalence. |
| Vocabulary inventory | Exactly 573 entries: 42 validated and all 531 provisional in scope. |
| Provenance split | Exactly 279 run additions plus 252 legacy provisional entries. |
| Semantic graph | 573 Concepts, 573 role bindings, 90 typed candidates, zero graph integrity failures. |
| Occurrence dry run | 2,400 existing coded occurrences reconciled without changing a Claim code or running synthesis. |
| Projection stability | Two independent projection generations were byte-identical. |
| Publication state | `publication_enabled=false`; active vocabulary unchanged. |

The final compile check passed. The full regression result was **918 passed, 1
skipped, 1 non-failing Starlette/httpx deprecation warning**. Focused fixtures
cover different contrasts in one family; multiple time points/measures; primary
plus sensitivity estimates; a three-arm/shared-control dependency; qualitative,
incomplete, and out-of-scope siblings; missing estimand attributes; collision and
reload; scoped overlays; view switching; multi-role concepts; contextual BMI
qualifiers; citations and threshold wrong-role cases; composites; contradictory
and one-to-many mappings; non-transitive close edges; publication-disabled
candidate methods; and the integrated Normalize-to-Canonicalize path.

### Independent post-fix checklist double-check

The frozen lists were reread after the implementation and final regression, not
merely inferred from the implementation plan.

- **E2-01 through E2-16: pass.** Evidence is split across
  `test_claim_hierarchy.py`, `test_hard_problem_integration.py`,
  `test_review_hierarchy_scope.py`, `tests/webapp/test_claims_view.py`, the full
  regression suite, and the v3 real-snapshot report. A regression discovered
  during this review—human correction could leave stale parent membership—was
  fixed by recalculating hierarchy IDs after correction while preserving the
  stable review binding; the formerly failing prefix-era test and full suite
  then passed.
- **N5-01 through N5-16, N5-19, and N5-20: pass for software acceptance.**
  Evidence is in `test_semantic_registry.py`,
  `test_normalization_governance.py`, `test_hard_problem_integration.py`, the
  existing atomic vocabulary-publication tests, and the v3 report. There is no
  first-target-wins, blind transitive closure, automatic cross-role rejection,
  destructive code rewrite, implicit synthesis, or publication path in
  recommendation-only reconciliation.
- **N5-17 and N5-18: not yet scientifically accepted.** The software now emits
  the blinded stratified reference packet and action-specific metrics scaffold,
  but the two independent human reviews, adjudication, confidence intervals,
  and predeclared precision thresholds have not been completed. Accordingly the
  correct final state is **software accepted / automatic semantic publication
  disabled**, not “validated automatic reconciliation.”

## 2026-10-02 — Paired debug audit of Claim-count change after EXT-002

This audit asks whether the new
`ClaimFamily -> EstimandNode -> contrast-specific Estimate` design increased the
number of stored Claims, as expected when contrasts, analyses, measures, and
time points are no longer collapsed into a broad `outcome × population` unit.

### Comparison scope and denominator

The raw whole-run totals, 1,097 old Claims versus 1,663 new Claims, are not a
valid paired comparison. The old run nominally extracted 78 Studies and included
wrong-article full text, while the new run retained 56 identity-verified Studies.
The paired analysis therefore used only the 53 Studies that had the same frozen
Study identity, usable identity-matched full text in the old snapshot, and a
completed identity-verified extraction in the new run.

Audit inputs were read from:

- old store: `dai/server_snapshots/2026-09-28_bigred_validation_run_20260831/validation_run_20260831/02_pipeline_store`;
- new store: `dai/paired_regression_20261001/03_run_output/downstream_store`;
- cohort reconciliation: `dai/paired_regression_20261001/03_run_output/old60-vs-new56-reconciliation.json`.

### Paired result

| Measure | Old run | New run | Difference |
| --- | ---: | ---: | ---: |
| Same identity-correct usable Studies | 53 | 53 | 0 |
| Persisted Claim/Estimate records | 742 | 1,502 | +760 (+102.4%) |
| Median records per Study | 11 | 25 | +14 |

Forty-eight of the 53 Studies increased, one was unchanged, and four decreased.
Thus, on the same clean Study cohort, the new run produced 2.02 times as many
persisted result records as the old run.

### Hierarchy decomposition

The 1,502 new persisted Estimate records resolve to:

| New hierarchy level | Unique records |
| --- | ---: |
| ClaimFamily / outcome-population parent | 1,189 |
| EstimandNode | 1,464 |
| Contrast-specific Estimate | 1,502 |

Relative to a one-record-per-Family projection, explicit estimand and contrast
children contribute 313 additional persisted Estimate records. The atomic
Estimate count is therefore 26.3% above the Family count; those 313 records are
the directly observable within-new-run expansion associated with retaining
child estimates rather than serializing only broad parents.

The old store was not truly parent-only even though its extraction and
reconciliation prompts described a Claim as `outcome × population`. Its stored
identity already included intervention and comparator. A case-normalized raw
collapse of the 742 old records by Study, outcome label, and population label
produced approximately 593 broad units, leaving 149 additional records across
108 repeated broad units (maximum seven records for one unit). This confirms the
original defect: contrast specificity was already partly present in storage but
was not represented consistently in extraction/adjudication semantics. The new
hierarchy formalizes and makes that structure auditable; it did not introduce
contrast specificity into a previously pure parent-only store.

### Interaction with full-document coverage

Claim-count growth cannot be attributed to hierarchy alone because EXT-001 and
the extraction prompts also changed. Stratification by the old 24,000-character
boundary showed:

| Old source coverage group | Studies | Old records | New records | Change |
| --- | ---: | ---: | ---: | ---: |
| Old rendered text >24,000 characters | 44 | 655 | 1,359 | +704 (+107.5%) |
| Old rendered text <=24,000 characters | 9 | 87 | 143 | +56 (+64.4%) |

The larger increase in formerly truncated Studies is consistent with recovery
of later-document evidence. However, the substantial increase in short Studies
also shows that the revised extraction contract and explicit hierarchy affected
yield independently of the chunk-coverage fix.

### Debug conclusion and limitation

**Observed result:** the clean paired Estimate count increased from 742 to
1,502, while the new data contain 1,189 broad Claim families. The new design
therefore behaves in the expected direction and preserves 313 explicit child
estimates beyond a one-record-per-parent representation.

**Attribution limit:** the full +760 difference must not be described as caused
solely by EXT-002. It combines full-document coverage, revised prompts and
extraction behavior, relevance/content rules, and the explicit hierarchy. A
causal decomposition would require a controlled A/B run on identical full-text
inputs with only the old versus new Claim-unit prompt and persistence contract
changed.

### Historical prompt contradiction and interpretation

The old behavior was verified against Git commit
`70adef86a0ccecc79f769d679240c5506d64065f`. The contradiction occurred inside
one dynamically assembled system prompt:

- `agent/openrouter_extractor.py` lines 81-82 stated
  `claim = ONE (outcome x population) pair`;
- the `synthesis` tier in the same prompt required the pooled primary estimate
  and every prespecified subgroup to be emitted as separate Claims with the
  subgroup-specific intervention;
- `agent/dual_extractor.py` lines 29-30 told the judge that the grain was one
  `outcome x population` and to merge A/B Claims describing the same pair.

The RCT tier did not explicitly say to merge contrasts. It merely lacked the
synthesis tier's separate-subgroup exception and therefore inherited the broad
base rule. No deterministic `groupby(outcome, population)` followed the judge;
each returned JSON object was persisted separately, and the old ID included
intervention and comparator. Consequently the old system was inconsistent rather
than uniformly coarse: details that the judge returned separately could survive,
whereas information already merged by the judge could not be reconstructed by
storage. Same-PICO differences in time, analysis, or estimate also remained at
risk of ID collision and overwrite.

The EXT-002 change deliberately altered that legacy behavior; it was not a
prompt-only repair. The extractor and judge now use atomic estimates and forbid
merging solely on outcome/population. The schema records estimate attributes,
the deterministic hierarchy assigns Family/Estimand/Estimate identities,
differing collisions are preserved and flagged rather than overwritten, and
integrity checks validate the parent-child graph. This applies across study
types. Study-specific tiers add extraction content and metadata; they no longer
define incompatible Claim grains. Family is the broad navigation/grouping view,
not permission for automatic statistical pooling.

### Paired recovery audit for the 61 historically truncated extractions

The historical `61/78` figure refers specifically to the 78 Studies with old
Claim links, not to all 92 saved XML files. Re-rendering those sources and
checking embedded PMID against the frozen Study identity separated the 61 into:

| Historical >24,000-character group | Studies | New-run disposition |
| --- | ---: | --- |
| Correct article identity | 44 | 44/44 identity-verified, complete chunk plan, no pending extraction, successful final extractor call |
| Wrong article saved under the Study | 17 | Wrong source excluded; correct target full text was not recovered in this run |

For the 44 valid paired articles, the new extraction covered 153 chunks and
produced 1,359 Claims. Forty-two of the 44 had evidence after the former 24,000-
character boundary: 457 Claims carried 1,687 such evidence spans, with the
latest anchor at character 46,939. The remaining two Studies completed full
coverage but their final Claims did not require a post-boundary anchor. This is
direct evidence that the new run used later-document content, while not claiming
that every scientifically possible missed Claim was recovered without a human
gold standard.

The 17 wrong-source Study IDs were:
`s_06d1df6990`, `s_0e88fd2601`, `s_1327e9b9ad`, `s_1524696693`,
`s_5ce9a323cf`, `s_5d28560544`, `s_7fd331636e`, `s_81c3486ee9`,
`s_8814969efd`, `s_896f1b3647`, `s_9f5baa59f7`, `s_a359ab23a2`,
`s_c9fe77d07a`, `s_ce586a7fd1`, `s_d1a2a4293c`, `s_d1a5426dc3`, and
`s_d9e4588bda`. They should be described as correctly removed noise, not as
recovered target articles.

### Cost note for the paired debug run

The old provider-level token and billing ledger was incomplete. Reconstruction
places the old run at approximately 47-94 million tokens and USD 123-256; this
is a broad estimate, not an invoice. The new run has approximately USD 160.99
of auditable/estimated execution cost and 48.28 million tokens: extraction and
verification USD 80.54, normalization experiments USD 78.39, and evidence repair
USD 2.06. The two principal stages therefore each cost approximately USD 80,
and cost optimization remains an explicit operational TODO.
