# Checkpoint Import and UI Integration Runbook

Date: 2026-10-18
Status: Local implementation and acceptance complete; GitHub handoff pending
Working branch: `checkpoint-import-and-ui-integration-2026-10`

## Objective

Add a traceable historical-checkpoint import workflow to Living Evidence. The
workflow will validate a selected historical checkpoint, create a new store,
record import lineage, and allow compatible downstream stages to continue. A
shared import service will support both a command-line entry point and the Web
interface.

This branch also integrates the updated research interface from `shuyan-ui`
with the previously validated pipeline-hardening work.

## Frozen inputs

### Pipeline-hardening baseline

- Branch: `pipeline-validation-hardening-2026-10`
- Commit: `fa6a6fd8714cda500d3f4c57813731228f4247b5`
- Commit subject: `feat: harden evidence pipeline from retrieval through normalization`
- Baseline status at task start: clean working tree

### UI integration source

- Branch: `shuyan-ui`
- Frozen commit: `286a10745ed0e858aea90fb6ddf80ae41e20bf29`
- Commit subject: `Improve research UI and harden evidence pipeline validation`
- Reference worktree: `code/living-evidence-shuyan-ui`

## Agreed design

The central transfer services will:

1. Select a historical store checkpoint and version.
2. Validate required files, stage completeness, schema compatibility, and
   protocol compatibility.
3. Export the checkpoint into a versioned portable bundle with a manifest and
   file-level and aggregate checksums.
4. Discover and validate bundles in a configured exchange directory.
5. Import a validated bundle into a new target store.
6. Rebase store paths and reconcile checkpoint and active-version metadata.
7. Record source store, source phase and version, bundle identity, import time,
   validation results, and lineage.
8. Expose the resulting store to the Web interface and allow the next
   compatible downstream stage to run.

The CLI and Web interface will call the same export and import services and
receive the same structured validation, export, and import reports.

## Checklist

- [x] Freeze the validated pipeline-hardening baseline.
- [x] Create branch `checkpoint-import-and-ui-integration-2026-10` from the
      hardening baseline.
- [x] Integrate frozen commit `286a107` from `shuyan-ui`.
  - [x] Review pipeline-related changes.
  - [x] Resolve merge conflicts with explicit decisions.
  - [x] Run focused UI, checkpoint, protocol-freshness, and extraction tests.
- [x] Implement the central historical-checkpoint import service.
  - [x] Source selection and dry-run inspection.
  - [x] Completeness and compatibility validation.
  - [x] Safe creation of a new target store.
  - [x] Store-path and checkpoint-catalog reconciliation.
  - [x] Import lineage and structured report.
  - [x] Downstream continuation decision.
- [x] Define portable checkpoint bundle format version 1.
  - [x] Standardize `manifest.json` and `payload/` archive layout.
  - [x] Establish `checkpoint-bundles/` as the default exchange directory.
  - [x] Document content, integrity, compatibility, and access invariants.
- [x] Implement and validate the central checkpoint export service.
  - [x] Reuse checkpoint completeness and compatibility inspection.
  - [x] Exclude recursive catalogs and known sensitive configuration paths.
  - [x] Write an immutable ZIP bundle through a temporary file.
  - [x] Verify every file and the aggregate payload after export.
- [x] Adapt the central import service to portable bundles.
  - [x] Validate archive paths, manifest, checksums, ledger, protocol, phase,
        and schema before extraction.
  - [x] Safely extract only manifest-enumerated files.
  - [x] Record bundle identity and SHA-256 in imported lineage.
- [x] Complete one real checkpoint export-to-import acceptance cycle.
- [x] Add the CLI checkpoint-bundle workflow.
  - [x] Export a selected checkpoint.
  - [x] List bundles in the exchange directory.
  - [x] Inspect a bundle and proposed target store.
  - [x] Dry-run and materialize an import.
- [x] Add the Interface checkpoint-bundle workflow.
  - [x] Add project-library import discovery and preview.
  - [x] Import a validated bundle as a new registered project.
  - [x] Add checkpoint-page export selection and preview.
  - [x] Export to the configured exchange directory.
- [x] Complete isolated validation.
  - [x] Development store.
  - [x] CLI import store.
  - [x] Interface import store.
  - [x] CLI/Interface paired comparison.
  - [x] Downstream continuation test.
- [ ] Complete delivery.
  - [x] Full regression suite.
  - [x] Finalize this runbook and acceptance report.
  - [ ] Push the integration branch.
  - [ ] Open a pull request.
  - [ ] Publish the approved checkpoint validation bundle with manifest and
        checksum.

## Planned validation layout

All target stores will be generated from the same frozen historical source.

```text
checkpoint-import-validation/
|-- source-history/          # frozen source checkpoint
|-- checkpoint-bundles/      # portable exchange archives
|-- development-store/       # implementation and failure-path testing
|-- cli-import-store/        # CLI end-to-end acceptance
`-- ui-import-store/         # Interface end-to-end acceptance
```

The paired comparison will verify scientific content, stage state, active
checkpoint selection, lineage, and downstream readiness. Expected audit-field
differences such as import method and import timestamp will be reported
separately.

## UI-source investigation completed before integration

The direct final-tree comparison between the hardening baseline and frozen
`shuyan-ui` commit identified 39 changed files. Most changes are in Web routes,
templates, Web tests, and generated Review/Dashboard presentation. The UI
source also changes a limited set of pipeline-state behaviors:

- protocol changes invalidate dependent phase progress;
- extraction reruns under a changed protocol and uses a protocol-versioned
  chunk-checkpoint namespace;
- checkpoint restore retains the checkpoint catalog and records active
  versions separately;
- dashboard freshness is tied to the protocol version;
- `ProjectState` carries project and version-freshness metadata.

Eight focused unit tests covering checkpoint version behavior and extraction
after protocol changes passed in the frozen `shuyan-ui` worktree on
2026-10-18.

## Change log

### 2026-10-18 — Task initialization

- Froze the hardening baseline and the UI-source commit.
- Created the integration branch and worktree.
- Recorded the agreed architecture, checklist, and validation layout.

### 2026-10-18 — `shuyan-ui` integration

- Merged frozen commit `286a107` with a two-parent merge.
- Resolved 13 conflict files. Resolution retained the validated hardening data
  structures and adopted the UI source's newer presentation, protocol
  freshness, active-checkpoint, and checkpoint-catalog behavior.
- Corrected one pre-existing defect carried by the hardening parent into the
  automatic merge: the Review template already contained the working
  claim-relevance handler inside its script and a duplicate copy after the
  closing HTML tag. The `shuyan-ui` parent contained only the working copy.
- Verified Python source compilation and parsed all 20 Jinja templates.
- Focused pipeline/state/generated-page tests: 23 passed after the template
  correction.
- Complete non-Web regression: 892 passed, 1 skipped.
- Focused Web regression: 55 passed.
- One additional Windows symlink-safety test could not create its setup
  symlink because the host account lacks the Windows symlink privilege. The
  failure occurred before the project route was invoked.
- The host's existing unpinned FastAPI/Starlette installation required a
  separate, explicitly versioned Python 3.12 test environment for reliable
  TestClient execution. The repository dependency declarations were left
  unchanged during this integration step.

### 2026-10-18 — Core checkpoint-import service

- Added one shared import service for subsequent CLI and Interface entry
  points.
- Added read-only inspection with source phase/version selection, a complete
  file manifest, per-file SHA-256 checksums, an aggregate content checksum,
  protocol fingerprint, extraction-schema inspection, phase completeness,
  normalization completion-gate validation, and a recommended continuation
  stage.
- Classified structural and compatibility failures as blocking errors. Stage
  incompleteness and recoverable older-schema conditions remain importable and
  point the new store to the phase that must resume.
- Added path and content protections for existing targets, targets inside the
  source store, path traversal, symbolic links, malformed state or study JSON,
  future extraction schemas, missing counted artifacts, and nested checkpoint
  catalogs.
- Implemented atomic target creation through a temporary sibling directory.
  Failed imports remove the temporary copy and leave the requested target
  absent. Existing targets remain unchanged.
- Rebased `state.store_path`, preserved the historical scientific content,
  rebuilt a self-contained checkpoint catalog at local version 1, set the
  active checkpoint pointer, and recorded the source store, phase, version,
  content checksum, protocol checksum, validation findings, and continuation
  decision in lineage and a persistent audit report.
- Historical absolute paths inside immutable run-audit records remain source
  provenance. Operational source paths in the ingest index are relative, and
  the live ledger path is rebased to the target store.
- Core importer tests: 15 passed, covering dry-run, successful import,
  partial-stage resume, old/missing/future schema handling, missing state,
  overwrite prevention, cleanup after injected failure, normalization gate
  failure, stale claims fingerprint, nested targets, nested catalogs, and path
  traversal.
- Related checkpoint, ledger, and normalization regression: 49 passed.
- Technical smoke-test dry-run and import acceptance used `demo-ui` checkpoint `find/v2`.
  The source had 14 files and 365,993 bytes, passed validation, and reported
  `extract` as the next stage. The imported target rebased its store path,
  recorded one import-lineage event, created local checkpoint `find/v1`, and
  exposed `find/v1` as active.
- Independent scientific-content comparison excluded the intentionally changed
  ledger and generated import audit/checkpoint records: all 13 remaining files
  matched byte-for-byte by SHA-256 with zero differences.

### 2026-10-18 — Portable export and bundle-based import

- Added the version-1 `.lecp.zip` checkpoint-bundle contract, documented in
  `docs/checkpoint-bundle-format.md`.
- Added `checkpoint-bundles/` as the default, Git-ignored exchange directory
  and a shared discovery function for future CLI and Interface consumers.
- Added atomic checkpoint export with manifest generation, sensitive-path
  exclusion, full-text disclosure, per-file SHA-256, aggregate payload
  checksum, archive checksum, and post-write validation.
- Added safe bundle inspection and extraction with path traversal,
  case-collision, duplicate entry, unlisted file, missing file, encrypted
  entry, malformed ledger, protocol mismatch, project mismatch, phase-state
  mismatch, schema mismatch, size mismatch, checksum mismatch, and payload-size
  protections.
- Adapted the importer to accept a validated bundle, preserve the common
  inspection/report model, record `checkpoint-bundle-import` lineage, and use
  the same atomic target-store materialization as local recovery imports.
- Export and bundle-import tests: 14 passed. Combined transfer, checkpoint,
  ledger, and normalization regression: 63 passed.
- Complete non-Web regression after configuring the isolated test environment
  for subprocess imports: 921 passed, 1 skipped.
- Created the first technical smoke-test bundle from `demo-ui/find/v2`:
  `demo-ui__find__v2__20261018T180000Z.lecp.zip`.
- Bundle validation reproduced 14 payload files, 365,993 bytes, and aggregate
  content SHA-256
  `1b6f9b63a9c15dc08b988f9b2ecad0885498db2937199c1c00ee986fac5688ea`.
  The archive SHA-256 is
  `a1597695c9afce04444153c05381ee942bffa83405e285adfd75d32f41183d01`.
- Imported the bundle into an isolated new store. The live path was rebased,
  `find/v1` became the local active checkpoint, bundle lineage was recorded,
  and `extract` was retained as the next compatible stage.
- Paired scientific-content comparison found all 13 content files identical by
  SHA-256 with zero differences after excluding the intentionally regenerated
  ledger, import audit, and local checkpoint catalog.

### 2026-10-18 — Formal Normalization checkpoint acceptance

- Selected the paired-regression store's latest Normalization checkpoint,
  `downstream_store_with_bioportal/_checkpoints/normalize/v8`, as the formal
  transfer source.
- Corrected checkpoint inspection so extraction-schema requirements apply to
  studies that contributed extracted claims. The source contains 56
  studies with schema-v4 extraction output and 53 studies with no claims after
  full-text access or identity disposition. The latter records remain valid
  historical study records and do not require an extraction schema.
- Added a regression case for an unextracted study without a schema. Focused
  importer and bundle tests: 30 passed. Related checkpoint and Normalization
  regression: 89 passed.
- Re-inspection found 7,382 files and 470,356,357 payload bytes, schema version
  4, no re-extraction requirement, and `normalize` as the continuation stage.
- Normalization is technically complete. The completion gate remains blocked
  by 9 protocol-specific claims lacking required PICO codes and 425 claims
  requiring semantic-proposal adjudication. The imported store therefore
  resumes at Normalization; Canonicalization unlocks after these items pass.
- Exported and validated
  `glp1-cancer-normalization-haoran-20261018-bundle.lecp.zip` (71.67 MiB). Archive
  SHA-256:
  `e3e13b5e019d297be9b7e76406cc290f5e589f579bf6e263f21bb035c00d7d63`.
  Aggregate payload SHA-256:
  `b98d6b746743b426088da6f2001d0be390670fc427cb6fd4d4886e3d516eab2a`.
- Imported the bundle into an isolated new store. The operational store path
  was rebased, local checkpoint `normalize/v1` became active, the original
  `normalize/blocked` state was retained, bundle lineage was recorded, and the
  recorded continuation stage was `normalize`.
- Paired validation checked all 7,381 immutable payload files other than the
  intentionally rebased `state.json` (469,393,055 bytes): zero files were
  missing and zero SHA-256 mismatches were found.
- Added `docs/glp1-cancer-normalization-haoran-20261018-bundle.en.md` as the maintained
  companion README for this checkpoint. It records the end-to-end data funnel,
  stage-specific units and dispositions, current Completion Gate status,
  continuation point, integrity identifiers, import expectations, and
  full-text sharing notice. An identical ignored copy sits beside the local
  `.lecp.zip` bundle for handoff.

### 2026-10-18 — CLI checkpoint-bundle workflow

- Added `checkpoint-export`, `checkpoint-bundles`,
  `checkpoint-bundle-inspect`, and `checkpoint-bundle-import` commands. Each
  command supports structured JSON output; transfer commands also provide a
  concise text view for interactive operation.
- The import command supports a non-mutating `--dry-run`, an explicit new
  target store, and an optional project name. Validation failures return a
  nonzero exit status with machine-readable issues.
- CLI transfer tests: 3 passed. Combined CLI, checkpoint-bundle, and existing
  checkpoint regression: 24 passed.
- Real-bundle inspection reproduced 7,382 files and 470,356,357 bytes and
  recommended `normalize` as the continuation stage. Dry-run completed without
  creating its target.
- The formal CLI import created an isolated store containing 109 study records
  and 1,663 claim records, rebased the operational path, created one audit
  report, and activated local checkpoint `normalize/v1`. The imported
  Normalization phase remains `blocked` pending the recorded completion-gate
  work.

### 2026-10-18 — Interface checkpoint-bundle workflow

- Added a dedicated Import checkpoint card to the project library. The import
  workflow lists bundles from the configured exchange directory, requires a
  new project name, previews source identity, phase/version, file and byte
  counts, phase state, continuation stage, checksum, checkpoint counts, and
  validation findings, then registers and opens the imported project.
- Added an Export bundle entry to each project's Checkpoints page. The export
  workflow selects one recorded phase/version, previews the validated payload,
  and writes the resulting bundle into the shared exchange directory.
- Both confirmation actions bind to the checksums shown during preview. A
  changed checkpoint or bundle requires a fresh preview.
- Added configurable `--bundles-root` support to the Web application while
  retaining `checkpoint-bundles/` as the default exchange directory.
- Added protections for bundle-directory traversal, symbolic-link selection,
  project-name collision, existing targets, corrupted archives, and changed
  content between preview and confirmation.
- Interface transfer tests: 5 passed. Complete Web regression: 86 passed and
  1 host-dependent test deselected. The deselected setup requires Windows
  symbolic-link privilege and matches the limitation recorded during UI
  integration.

### 2026-10-18 — Integrated CLI and Interface acceptance

- Used the same formal
  `glp1-cancer-normalization-haoran-20261018-bundle.lecp.zip` bundle for both
  entry points.
- CLI import created `.pytest-tmp/formal-cli-import`; Interface import created
  `.pytest-tmp/formal-ui-stores/glp-1-cancer-ui-acceptance`. Both stores contain
  109 study records and 1,663 claim records, activate local checkpoint
  `normalize/v1`, retain `normalize/blocked`, and record `normalize` as the
  next stage.
- Compared all 7,381 immutable manifest files other than the intentionally
  rebased `state.json` against the bundle checksum catalog in both imported
  stores. Missing files: 0. SHA-256 mismatches: 0.
- Both audit reports retain the same bundle SHA-256
  `e3e13b5e019d297be9b7e76406cc290f5e589f579bf6e263f21bb035c00d7d63`
  and aggregate scientific-content SHA-256
  `b98d6b746743b426088da6f2001d0be390670fc427cb6fd4d4886e3d516eab2a`.
- CLI and Interface show the same Completion Gate: blocked by 9
  protocol-specific claims without required PICO codes and 425
  protocol-specific claims awaiting semantic-proposal adjudication.
- The first real Interface readback exposed an integration inconsistency: the
  imported ledger preserved a historical `find=pending` value, so the project
  Overview initially recommended Find despite the validated import lineage
  recording Normalize. Continuation guidance now reads the latest import
  lineage while preserving the historical ledger. Project library, Overview,
  CLI status, bundle inspection, and import reports now agree on Normalize.
- The imported Interface project opens its Normalize page successfully and
  displays its Completion Gate context. This confirms that the registered
  store can enter the recorded continuation stage.
- Focused transfer regression after the continuation fix: 39 passed.
- Final repository regression after embedded-instruction support: 1,015 passed,
  1 skipped, and 1 host-dependent
  Windows symbolic-link test deselected. One Starlette deprecation warning is
  present in the existing test environment.

### 2026-10-18 — Delivery naming and English documentation

- Renamed the formal artifact to
  `glp1-cancer-normalization-haoran-20261018-bundle.lecp.zip`, making the scope,
  stage, owner, and bundle date explicit.
- The final archive SHA-256 after instruction integration is
  `fc856534775df1f43a7509fed2dc327d1089c1cb33de0ec88d77ed7ce9b34d56`.
- Added the English bundle guide
  `glp1-cancer-normalization-haoran-20261018-bundle.en.md`.
- Placed an English README copy beside the local bundle for controlled-storage
  delivery. The final delivery contains English instructions only.

### 2026-10-18 — Manifest-validated embedded instruction

- Extended the exporter to generate a root-level
  `<bundle-name>-instruction.md` for every new bundle. The summary records the
  protocol scope, stage/version, owner, creation time, continuation stage,
  Completion Gate, key checkpoint counts, payload integrity, import commands,
  and access notice.
- Added owner entry points to CLI (`checkpoint-export --owner`) and Interface
  export. Scope is read from the frozen protocol in the selected checkpoint.
- Added the instruction filename, byte count, and SHA-256 to `manifest.json`.
  Inspection now verifies its path, presence, size, checksum, and UTF-8
  encoding. Undeclared root files and instruction tampering block import.
- Preserved read compatibility for version-1 bundles created before embedded
  instructions were introduced.
- Regenerated the formal bundle from `normalize/v8` with owner `Haoran` and
  embedded instruction
  `glp1-cancer-normalization-haoran-20261018-bundle-instruction.md`.
- The payload aggregate SHA-256 remains
  `b98d6b746743b426088da6f2001d0be390670fc427cb6fd4d4886e3d516eab2a`.
  The final archive SHA-256 is
  `fc856534775df1f43a7509fed2dc327d1089c1cb33de0ec88d77ed7ce9b34d56`.

### 2026-10-18 — Operator handoff guide

- Added `docs/checkpoint-transfer-user-guide.md` as the English operating manual
  for the CLI and Web Interface entry points.
- Documented setup, checkpoint selection, export, inspection, dry-run import,
  formal import, post-import verification, Interface navigation, expected files,
  troubleshooting, handoff requirements, and access controls.
- Linked the guide from the repository README and the formal GLP-1 cancer bundle
  handoff document.
- Revised the manual for its direct user audience: import precedes export, each
  operation includes Interface and CLI instructions, and recipient-oriented
  troubleshooting and handoff checklists were removed.
- Clarified the one-time application setup, including the required code branch,
  Python version, isolated environment, user dependencies, environment
  activation, command verification, and later-session startup.

### 2026-10-24 — Online imported-project state and results debug

Context:

- The first live demonstration confirmed that the formal bundle could be
  imported and opened on the Lightsail deployment.
- The imported data were present: the Overview counted 109 accepted studies
  and 1,663 claims, and the Find page could browse the accepted studies.
- Stage pages and continuation guidance did not consistently represent the
  imported scientific state. The deployed application recommended Normalize,
  showed missing active versions for upstream stages, and provided no linked
  view of the imported or normalized claims.
- Shuyan's UI baseline (`shuyan-ui` commit `286a107`) is already merged at
  merge commit `3606046`. The remaining discrepancy is concentrated in the
  checkpoint-import state adapter, result-page context, and wheel packaging.

Suspected and reproduced issues:

1. Import materialization intentionally rebases the selected source checkpoint
   to local `normalize/v1` and clears source-local checkpoint references. The
   stage version panels therefore report Find and Extract as "not yet run"
   even though their artifacts are included in the imported Normalize
   snapshot.
2. `imported_resume_stage()` treats `normalize/blocked` as an unfinished
   Normalize execution. The formal checkpoint records
   `technical_complete=true`, while its Completion Gate remains open for 9
   protocol-specific claims lacking required PICO codes and 425 claims awaiting
   semantic-proposal adjudication. The Interface should present "Normalization
   completed; review required before synthesis" and recommend reviewing the
   recorded gate.
3. Overview combines current artifact counts with historical incremental phase
   counters. This produces internally inconsistent values such as 1,663 stored
   claims beside the last incremental Extract count of 90.
4. The Extract template exposes execution controls without a browseable view of
   the 109 imported studies, 56 studies with claims, 53 studies awaiting usable
   full text, and 1,663 current claims.
5. The Normalize GET page does not load the active checkpoint result and has no
   claim-level result browser. Normalized codes live in the same 1,663 claim
   nodes (`Facet.code`, `codes`, `proposal_refs`, and `code_status`), so the
   Interface currently has no discoverable route to inspect them.
6. Review-page generation succeeds from the formal bundle when run from the
   source tree and produces a 20.35 MiB self-contained page for 56 studies and
   1,663 claims. The deployed wheel omits
   `living_evidence/tools/review/template.html`, causing the live
   "Generate review page" action to return HTTP 500.

Repair plan and acceptance checkpoints:

- Add an imported-stage presentation layer that distinguishes artifact
  availability, execution completion, active local checkpoint, source
  checkpoint provenance, Completion Gate status, and downstream readiness.
- Present upstream Find and Extract artifacts as included in the imported
  Normalize checkpoint without registering nonexistent local checkpoint
  snapshots.
- Change the imported Normalize call to action to review the stored
  normalization results and gate findings.
- Add browseable Extract and Normalize result views with study/claim summaries,
  filters, and bounded pagination. Link the Overview claim count and
  normalization recommendation to those views.
- Package the static review template and surface review-generation failures as
  actionable Interface messages.
- Validate the formal bundle in both source-tree and built-wheel modes, then
  deploy the same verified revision to Lightsail and recheck every stage page.

Implementation and local acceptance:

- Added imported-checkpoint presentation metadata that reads the recorded
  source phase/version and the rebased local checkpoint separately. Upstream
  stage pages now show that their artifacts are included in the imported
  `normalize/v8` snapshot while the active local checkpoint remains
  `normalize/v1`.
- Added a `normalize_review` continuation state. The formal run is presented as
  technically complete with an open Completion Gate, and the recommended
  action is now **Review normalization results**.
- Rebased the Overview summary on current store artifacts: 109 accepted study
  files, 56 studies contributing claims, and 1,663 claim files. Imported phase
  rows now identify source provenance and avoid presenting the last incremental
  Extract batch as the total result.
- Added paginated, searchable Extract results by study and Normalize results by
  claim. The Normalize view exposes PICO labels/codes, proposal status, review
  flags, checkpoint totals, and Completion Gate reasons.
- Added the review HTML template to wheel package data and replaced raw review
  generation failures with an Interface warning.
- Focused regression checks passed for imported continuation, Extract/Normalize
  browsing, and review generation. The related web suite passed 39 tests; its
  only unexecuted check requires Windows symlink privileges unavailable to the
  test account.
- Full regression result: **1,016 passed, 1 skipped, 1 deselected**. The
  deselected test is the same Windows symlink-permission check.
- Formal bundle acceptance passed for Overview, Extract, Normalize, and Review
  pages. Review generation returned HTTP 303 and produced a 21,340,791-byte
  self-contained page from the 109-study/1,663-claim project.
- Built `living_evidence-0.0.1-py3-none-any.whl` and confirmed that the installed
  package contains both `living_evidence/tools/review/template.html` and the
  revised stage templates.

Online deployment and acceptance:

- Published commit `6c1a64c898e78dde9ff889385cacec4a961b3944` to
  `checkpoint-import-and-ui-integration-2026-10` and deployed the same commit
  to the Lightsail application at `/srv/living-evidence/app`.
- Verified the deployed source archive SHA-256 as
  `4ce5d7c986cebc6115c2724c7df99352d4554bf724bbe75d9fe272b0779ec40a`.
- Preserved the existing configuration, formal bundle, imported store, and a
  timestamped copy of the preceding application tree during deployment.
- Confirmed that TrialRecruit remained on `127.0.0.1:8000` and Living Evidence
  remained on `127.0.0.1:8010` behind their existing Caddy routes.
- Confirmed HTTP 200 for the imported project's Overview, Extract, Normalize,
  and Review pages. The live pages report 109 studies, 1,663 claims, Extract
  page 1 of 5, Normalize page 1 of 67, and a technically complete
  normalization run with 9 missing-code and 425 semantic-adjudication gate
  findings.
- Confirmed that `living_evidence/tools/review/template.html` is installed in
  the server virtual environment. Live review generation returned HTTP 303 to
  the Review page without an Internal Server Error.
- The preceding Uvicorn process retained a background request during graceful
  shutdown. After the configured wait, systemd terminated that process and
  launched the verified revision successfully. Subsequent service logs contain
  successful page requests and review generation.

### 2026-10-24 — Dashboard generation packaging debug

Product clarification:

- The Web Interface is the shared knowledge-base production workbench for
  project administrators and reviewers. Both roles can use the same workflow
  views. The generated Dashboard is the downstream evidence view.
- The immediate quality-control priority is to classify and reduce the 1,083
  recorded `needs_review` flags to a tractable internal workload.
- The imported GLP-1 cancer project currently contains results through
  normalization. Running and accepting the remaining downstream pipeline is a
  separate tracked task before the final Dashboard can contain canonical
  questions, comparison clusters, distance results, and fidelity results.

Observed failure and diagnosis:

- The live **Build dashboard** action returned HTTP 500.
- The service traceback identified a `FileNotFoundError` for
  `living_evidence/tools/dashboard/template.html` inside the installed virtual
  environment.
- The same formal store generated a Dashboard successfully from the source
  checkout, confirming that incomplete downstream stages explain the empty
  Dashboard content and do not explain the server error.
- The wheel package-data configuration included the Review template and omitted
  the Dashboard template.

Repair and acceptance plan:

- Include `living_evidence.tools.dashboard/template.html` in wheel package
  data and add a regression check for both generated-page templates.
- Build and inspect the wheel, install the verified revision on Lightsail, and
  confirm that Dashboard generation returns a normal page for the current
  normalization-only store.
- The expected interim Dashboard has four available tabs with zero canonical
  questions, clusters, pairs, and fidelity studies until the downstream stages
  are run.

Local implementation and acceptance:

- Added the Dashboard template to setuptools package data.
- Added a fail-soft Web route that renders an actionable generation warning for
  file and data errors instead of returning an unhandled HTTP 500.
- Added package-data and route-error regression checks. The focused Dashboard
  suite passed **8 tests**.
- Built the wheel, inspected its archive, installed it into an isolated target,
  and generated a Dashboard from the formal 109-study/1,663-claim store using
  the installed package. Both Review and Dashboard templates were present.

Online repair and acceptance:

- Published commit `01cb95f303f681cb5bcd302d273edbb75d3a52c0` to the
  integration branch.
- Created a fresh stores-and-bundles backup at
  `/srv/living-evidence/backups/living-evidence-data-20261025T015955Z.tar.gz`.
- The server could not download the private GitHub commit archive without
  repository credentials. Its existing application source already contained
  the correct Dashboard template, so the live repair added the package-data
  declaration to the server source and installed the missing template into the
  current virtual environment. Deployment provenance records the runtime
  hotfix while retaining the preceding source commit identifier.
- Restarted `living-evidence.service` and passed the local health check on
  `127.0.0.1:8010`.
- Submitted the live Dashboard build for `glp1-cancer-imported`. The request
  returned HTTP 200 and generated a 466,113-byte `dashboard.html`. The interim
  result correctly reports zero questions because the imported project has not
  run the downstream aggregate, mismatch, and fidelity stages.

### 2026-10-24 — Review-claims workload reduction and faceted navigation

Priority 1 — reduce the human-review workload:

- Treat the current 1,083 unique claims carrying `needs_review` as a
  quantitative quality-control problem to resolve before redesigning the
  Review page.
- Build a reason-classification and handling matrix. For every reason, record
  its source stage, severity, whether it can be resolved automatically, the
  responsible role, whether it blocks synthesis, and whether it belongs in the
  ordinary workbench view.
- Separate scientific decisions requiring human judgment from deterministic
  repairs, recalculation or reverification candidates, duplicate flags, and
  informational notices.
- Report the starting unique-claim count, automatically resolved count,
  informationally downgraded count, merged duplicate count, remaining human
  review count, and synthesis-blocking count.

Priority 2 — add hierarchical faceted filtering:

- Present review reasons as expandable groups with checkboxes and live counts,
  following the interaction pattern used by shopping and vehicle-search sites.
- Show parent groups such as extraction/reconciliation, source verification,
  claim identity/integrity, relevance, and normalization. Expanding a parent
  reveals its specific review reasons and their counts.
- Allow multiple selections within and across groups. Always report the number
  of unique matching claims so a claim with several reasons is counted once.
- Provide clear-filter, human-review-only, and synthesis-blocking-only controls.
- Display every selected claim's complete reason list and the stage that
  produced each reason.

Implementation and acceptance sequence:

1. Analyze all current review flags and unique affected claims.
2. Freeze the reason-classification and handling matrix.
3. Implement automatic resolution, recalculation, reverification, merging, and
   informational downgrade rules.
4. Recalculate the residual human-review workload and synthesis blockers.
5. Implement the expandable multi-select reason filters with dynamic unique
   claim counts.
6. Validate the before/after counts, filter combinations, reason provenance,
   and deduplicated claim totals.

Priority 1 implementation — frozen operational classification:

| Disposition | Handling rule | Formal bundle count |
| --- | --- | ---: |
| Human review required | Uncertain protocol relevance, source/model mismatch, or an unresolved estimate-identity collision | 37 |
| Pipeline remediation required | Unsupported or technically incomplete verification, missing source support, or insufficient minimum claim content | 187 |
| Normalization governance | A remaining normalization proposal or terminology decision after higher-priority checks | 436 |
| Excluded and resolved | Claim is outside the protocol-specific synthesis scope | 66 |
| Informational and resolved | Historical flag is fully explained by the structured current state | 357 |

- The five dispositions are mutually exclusive and reconcile exactly to the
  1,083 historically flagged claims: `37 + 187 + 436 + 66 + 357 = 1,083`.
- Classification follows the precedence order scope exclusion, human
  scientific judgment, pipeline remediation, normalization governance, and
  informational closure. A claim therefore appears in one operational queue.
- All 191 claims carrying a legacy identity-collision reason belong to 65
  collision groups. Every group now has unique estimate identifiers under the
  v2 claim hierarchy. These historical reasons are retained as resolved audit
  provenance. Any future group with a missing or repeated estimate identifier
  enters the human-review queue.
- Raw `review_reasons` remain stored on each claim. The derived
  `claim-review-workload-v1` assessment controls workload presentation and can
  be recalculated from the scientific records.
- Overview now presents 37 human decisions, 187 pipeline-remediation items,
  and 436 normalization-governance items as separate work queues.
- Extract reports human-review claims by study. Normalize supports filters for
  human review, pipeline remediation, normalization governance, and resolved
  audit flags. Each claim retains an expandable view of its original reasons.
- Review Claims reports the complete workload reconciliation and generates a
  human-review page containing only the 37 claims that require scientific
  judgment. The formal output contains 37 claims across 18 studies.

Priority 1 acceptance:

- Focused workload, review-generation, CLI, and Web suites: **69 passed**.
- Formal-store read validation: 1,663 claims, 1,083 historical flags, 0 claim
  read errors, and exact disposition reconciliation.
- Formal Normalize filters returned 37 human-review, 187 remediation, and 436
  governance claims.
- Formal human-review generation produced 37 claims from 18 studies; every
  emitted claim carried `human_review_required=true`.
- Direct Jinja rendering of Review and Normalize completed successfully with
  the formal store. The Review page displays 37 current human decisions and
  retains the 1,083 historical flags as an audit-trail total.
- Imported human decisions immediately leave the pending human-review queue;
  subsequent Overview, Normalize, CLI queue, and generated Review views use
  the recalculated residual count.
- Full regression acceptance: **1,026 passed, 1 skipped, 1 deselected**. The
  deselected security test requires Windows symbolic-link privileges that are
  unavailable to the current test account.

Online deployment and live-store acceptance:

- Published the workload implementation in commit `904a826` and the
  duplicate-claim-instance correction in commit `3d9fdb4`.
- Live acceptance identified 1,663 claim files with 108 instances sharing a
  legacy `claim_id`. The first lookup keyed assessments by `claim_id`, so those
  108 instances could be overwritten during aggregation. The classifier now
  indexes every in-memory claim instance independently; a dedicated regression
  test covers duplicate IDs with distinct estimate identities.
- The current server store contains 975 raw flags in its claim files. Its live
  disposition split is 37 human review, 187 pipeline remediation, 278
  normalization governance, 47 excluded/resolved, and 426
  informational/resolved. These five counts reconcile exactly to 975.
- The frozen formal bundle retains its previously accepted 1,083-flag
  population and the 37/187/436/66/357 split documented above. Both datasets
  produce the same 37-claim human queue and the same 187-item remediation
  queue; the current live store carries fewer normalization and exclusion
  audit flags.
- The live Review and Normalize routes returned HTTP 200. Normalize filters
  returned exactly 37 human-review, 187 remediation, and 278 governance
  claims for the current live store.
- Live Review generation returned HTTP 303 and produced 37 claims across 18
  studies. Every emitted claim carried `human_review_required=true`.
- `living-evidence.service` restarted successfully and deployment provenance
  now records commit `3d9fdb4`.

Deferred Interface polish backlog:

- **Home — action hierarchy and column balance.** Move `Project Library` to
  the left side of the page and place `Import a checkpoint` directly beneath
  it. Give `Create a project` a larger, more prominent treatment and place the
  demo entry directly below it. Preserve the existing actions and responsive
  behavior while improving the initial-page proportions and reading order.
  Bundle this change with a later group of low-priority Interface refinements.
- **Review Claims — Vocab panel dismissal.** The `Vocab` button opens the PICO
  vocabulary helper panel and currently acts as the only way to close it. Add
  click-outside dismissal and `Escape`-key dismissal while retaining the
  button toggle. Include interaction tests for opening, closing from the
  button, closing from the page backdrop, and closing with `Escape`. Bundle
  this change with a later group of low-priority Interface refinements.
- **Review Claims — Queue-summary visual hierarchy.** Reduce the font size and
  visual weight of the four queue-summary counts and labels (`Human decisions`,
  `Pipeline remediation`, `Normalization governance`, and `Resolved audit
  flags`). Tighten the card height and spacing so the summary functions as an
  operational navigation aid without presenting the issue counts as headline
  results. Preserve the current categories, counts, and responsive layout.
  Bundle this change with a later group of low-priority Interface refinements.
- **Demo replay — authentic workflow wording with action-level notes.** Keep
  every stage user-triggered and require the user to click each action in
  sequence. Use the same button labels and section descriptions shown during a
  real pipeline run. Place one short Demo-specific note beside the action it
  describes. For Find and screen, use: `In demo mode, this button loads the
  saved search and screening results.` Apply the corresponding saved-result
  wording beside the Extract, Normalize, Canonicalize, Mismatch, Fidelity, and
  Dashboard actions. Remove replay-oriented wording such as `load the frozen
  real search` from headings, section descriptions, buttons, and general page
  copy. Bundle these wording changes with the final Demo Interface review.
- **Find — restore the executable PubMed query and separate the cohort ID.**
  The current formal and replay projects display `paired-regression-fixed-109`
  because the 2026-10-01 paired downstream regression stored that fixed-cohort
  identifier in `state.query`. The bundle preserved it and the replay copied it
  from `fidelity/v3`. The executed PubMed/MeSH query remains available in the
  frozen input as `executed-query-reference-only.txt` and in the original
  2026-08-31 run state. During the consolidated repair, restore that executable
  query to the search-query field and give the paired-regression cohort its own
  provenance field, such as `input_cohort_id` or `run_context`. Preserve the
  frozen 109-study denominator and avoid triggering a search or downstream
  invalidation during the metadata migration.
- **Demo replay — editable inputs constrained to the recorded configuration.**
  Present the same editable text, numeric, selection, and option controls used
  by a real run. On each stage action, compare the submitted values with the
  frozen configuration that produced the recorded result. When a value differs,
  open an accessible explanation that identifies the supported Demo value and
  offers to restore it; advance the replay after the values match. Apply the
  same validation on the server so a crafted request cannot associate saved
  results with a different configuration. Record the accepted configuration in
  the Demo lineage event. Begin with the restored PubMed query and its recorded
  retrieval settings, then apply the pattern to later-stage controls.
- **Stage pages — move checkpoint provenance into a right-side rail.** `Data
  versions in use` identifies the active immutable checkpoint for the current
  stage and its relevant upstream stage, reports an imported source version,
  and permits switching when multiple local versions exist. Treat this as
  secondary operational provenance: retain stage inputs, actions, and results
  in the central column and place the version panel in a desktop right rail.
  Move the panel below the main content at narrower responsive breakpoints.
  Use a compact or sticky presentation when vertical space allows. Apply this
  layout explicitly to both Find and screen and Extract Evidence: their central
  columns retain stage actions, summary metrics, and study/claim results while
  checkpoint provenance occupies the right rail.
- **Demo replay — report the loaded source version accurately.** Advancing a
  replay currently updates phase status without creating a local active
  checkpoint, so the version panel can continue to say `not yet run` after
  saved artifacts have been loaded. Show the frozen source project/checkpoint
  and the latest loaded replay stage in the right-side provenance panel. Keep
  local checkpoint numbering separate from source lineage.
- **Find and screen — present accepted studies before the citation queue.**
  Place the accepted-study inventory immediately after the search-result
  summary so the usable evidence appears first. Move the citation-decision
  queue below the accepted studies. When its count is zero, omit the empty
  queue panel and retain the zero count in the compact result summary. When
  decisions are pending, render the complete queue after the accepted studies
  with its existing actions and provenance. Preserve direct anchors and result
  counts after reordering.
- **Find and screen — replace internal study IDs with PMID links.** The upper
  right corner of each study card currently shows an internal identifier such
  as `s_01d79624ef`. All 109 accepted records in the current checkpoint have a
  PMID. Display a compact, clickable `PMID 12345678` in that position, with DOI
  and then internal study ID as deterministic fallbacks when PMID is absent.
- **Find and screen — collapse accepted-study review details.** The current
  checkpoint marks 60 of 109 accepted studies with `needs_review=true`. The
  reasons include screening disagreement/tiebreak and low-confidence flags as
  well as later Extraction metadata conflicts involving funding, data sharing,
  code availability, protocol identifiers, and conflicts of interest. Add the
  number of accepted studies carrying review notes beneath the `109 accepted`
  summary and place a checkbox beside it. Keep per-study review reasons hidden
  by default; reveal them only when the checkbox is selected. Preserve the
  accepted status and keep each reason attached to its study.
- **Find and screen — retain stage identity for review reasons.** Study-level
  `needs_review` currently accumulates reasons across pipeline stages, which
  makes downstream Extraction metadata issues appear as Find-stage screening
  concerns. Classify or prefix review reasons by originating stage. In the Find
  view, summarize screening-related flags separately from downstream review
  notes while allowing the optional detail view to expose the full provenance.
- **Find and screen — three-module right rail.** Keep the long accepted-study
  inventory in the central content column. Place `Data versions in use`,
  `Citation queue`, and `Rejected studies` in a desktop right rail so queue and
  rejection status remain visible without scrolling past all accepted studies.
  Show a compact count and empty state when a module contains zero records. If
  records exist, allow the module to expand and use an independently scrollable
  detail region while preserving citation-decision actions and rejected-study
  provenance. On narrow screens, place the three compact summaries before the
  accepted inventory and expose their details through expansion controls.
- **Extract — separate the pre-run input state from extraction results.** The
  shared formal and replay route currently builds its inventory directly from
  every upstream file in `studies/`, so opening Extract after Find displays all
  accepted titles with zero claims before extraction has run. In the pre-run
  state, show a compact readiness summary such as `109 accepted studies ready
  for extraction` and keep the per-study extraction inventory hidden. After an
  extraction attempt or replay-stage load, show titles, claim counts, review
  counts, and outcome status. Preserve per-study visibility after partial or
  failed runs so retry and recovery remain actionable. Rename the current
  `Imported extraction results` heading to wording appropriate for the actual
  state.
- **Demo replay — load the curated 1,415-claim active set.** The selected
  `fidelity/v3` source is current and contains 1,699 immutable raw claim files,
  1,415 active files under `curated_claims/`, `claim-curation.json`, and the
  curation audit. The replay Extract asset map currently copies only `claims/`,
  so `active_claim_paths()` cannot resolve the curated layer and falls back to
  all 1,699 raw files. Copy `curated_claims/`, `claim-curation.json`, and the
  referenced curation receipt as part of the saved Extract result. Use 1,415 as
  the primary active-claim count throughout replay, review, normalization, and
  downstream pages. Retain 1,699 as a clearly labeled raw audit count. Add
  acceptance checks for 1,699 raw, 1,415 active, and 284 excluded claims. The
  increase from the earlier 1,663 raw claims reflects 36 claims added during
  subsequent full-text recovery.
- **Extract — simplify the primary result metrics.** Replace the separate
  `Accepted studies`, `Studies with claims`, `Studies without stored claims`,
  and `Claims extracted` cards with two primary measures. Display `56 / 109
  studies have claims` first and `1,415 active claims extracted` second for the
  current project. Derive the 53 studies without claims from the fraction and
  omit their separate card. Keep raw/audit counts available as secondary
  provenance. Calculate every value from the active store so the same component
  works for formal runs and replay projects.
- **Extract — search studies by public identifiers.** Extend the study search
  index from title and internal study ID to title, PMID, and normalized DOI.
  Update the field label and placeholder to advertise `Title, PMID, or DOI`.
  Retain internal-ID matching as a technical fallback without presenting it as
  the expected user search method. Apply the shared behavior to formal and
  replay modes and add identifier-search tests.
- **Safety gate before the Extract/Review workspace refactor.** Complete this
  gate immediately before implementation so the snapshot represents the exact
  pre-change baseline. Commit the accumulated Runbook updates, tag the stable
  revision as `pre-extract-review-merge-20261027`, and create the development
  branch `extract-review-unified-workspace-20261027`. Before deployment, record
  the live commit and preserve the service configuration, active project store,
  review decisions, and user database in a timestamped server backup. Document
  the backup path, checksums, and tested rollback procedure. Exclude
  `.codex-test-tmp/` from the snapshot. Begin the refactor only after the local
  repository is clean and the recovery artifacts have been verified.
- **Extract and Review Claims — create one unified evidence workspace.** Merge
  the two user-facing pages into a single `Extract & review evidence` workflow
  item while retaining the separate `extract` and `review` phase records,
  checkpoints, lineage, and Completion Gate semantics in the backend. The
  central column should contain the Extract action, extraction status, manual
  PDF recovery, the simplified study/claim summary, a unified filter bar, and
  the study inventory. Each study row should show its public identifiers,
  active-claim count, and pending-human-review count. Expanding a study should
  load its claims on demand; expanding a claim should show the structured PICO,
  effect result, source anchor, evidence, review reason, and recorded decision.
  Add filters for all claims, claims requiring a human decision, decisions
  already recorded, claims requiring no human decision, and studies with or
  without claims. When the human-review filter is active, expose the existing
  approve/reject/flag controls, correction field, reviewer note, and review
  status. Place `Data versions in use`, `Import human-review decisions`, the
  decision summary, and any retained export action in the desktop right rail;
  move these modules below the main workspace on narrow screens. Refactor the
  standalone generated Review payload into shared claim-detail and review
  components, and use lazy study/claim loading so the 56 studies and 1,415
  active claims remain responsive. Update the sidebar, Overview workflow,
  next-stage links, formal run, Replay Demo, tests, and documentation. Preserve
  the old `/review` route as a compatibility redirect to the unified workspace
  with the human-review filter selected.
- **Sidebar — use one continuous workflow sequence across topic groups.** Keep
  the `Research workflow`, `Synthesize evidence`, and `Evidence quality &
  results` headings as semantic group labels, and replace the isolated `a`,
  `b`, and `c` synthesis markers with the next numeric steps in the same
  workflow. After the confirmed Extract/Review merge, number the visible tasks
  continuously as: `1 Define the question`, `2 Find & screen`, `3 Extract &
  review evidence`, `4 Normalize terms`, `5 Review vocabulary`, `6 Organize
  questions`, `7 Compare evidence`, and `8 Explore evidence`. Fidelity remains
  an independently recorded backend phase and is presented as an integrated
  quality-check function within Extract & review evidence, with its aggregate
  results also available in Explore evidence. Apply the same
  sequence to the Overview workflow and any step references in Demo guidance,
  documentation, and accessibility labels. Add a navigation test that prevents
  future gaps, duplicate numbers, or alphabetic synthesis markers.
- **Stage pages — present pipeline status consistently in the page header.**
  The current templates expose the internal `PhaseStatus` enum as a loose badge
  beneath the description, which can render developer-facing text such as
  `PhaseStatus.done`, `pending`, or `blocked` without explaining its meaning.
  Treat phase status as useful workflow context and place one consistent status
  control on the same horizontal level as the page or section title, aligned to
  the right on desktop and below the title on narrow screens. Map internal
  states to user-facing labels: `Not started`, `In progress`, `Complete`, and
  `Blocked`. Pair `Blocked` with its recorded reason, upstream dependency, and
  next available action. Add accessible text and consistent colors while
  retaining the raw enum in provenance and diagnostic data. In the unified
  Extract/Review and Synthesis workspaces, show a separate header status for
  each retained backend phase.
- **Vocabulary Review — add a governed Web workflow between Normalize and
  Organize.** Create a dedicated `5 Review vocabulary` navigation page that
  turns the existing proposal-pool, deterministic triage, BioPortal enrichment,
  expert-review, publication-preflight, atomic-release, and reconciliation
  tools into one auditable interface. The page should show the active
  vocabulary version and fingerprint, vocabulary size, active proposal and
  affected-claim counts, quick-review and expert-review queues, pipeline-
  remediation items, and the current Normalization Completion Gate.

  Provide searchable filters for dimension, review tier, active-reference
  frequency, BioPortal evidence, duplicate/composite state, and decision
  status. Each proposal should expose its proposed label and code, dimension,
  active occurrences, example claims and source labels, nearby local concepts,
  BioPortal concepts/crosswalks, system recommendation, provenance, and current
  decision. Support governed decisions to map to an existing concept, add an
  alias or synonym, approve a new concept, merge duplicate proposals, correct
  a dimension, split a composite expression, reject, quarantine, or defer.
  Record reviewer identity, timestamp, rationale, evidence, affected claims,
  and source vocabulary release. Allow controlled bulk confirmation for the
  deterministic high-confidence review tier.

  Keep individual actions as draft decisions until publication. The publication
  area should preview the versioned vocabulary diff and impacted claims, run
  dimension/code/alias/external-identifier collision checks, create a backup,
  atomically publish a new release and receipt, reconcile only affected claim
  fields without a paid LLM call when the decision is deterministic, and
  recompute the Normalization Completion Gate. Published mappings and aliases
  become deterministic local matches for later runs and therefore reduce LLM
  fallback. Restrict publication to an authorized role while allowing assigned
  reviewers to prepare decisions. Keep Organize unavailable until the effective
  review state and Completion Gate satisfy the configured downstream policy.
  Formal runs and Replay share the page structure; Replay applies the recorded
  decisions and release inside its isolated project with zero external/model
  calls.
- **Canonicalization and Mismatch — create one Synthesis workspace.** Replace
  the two sparse action-only pages with one results-oriented workspace while
  retaining the separate `canonicalize` and `mismatch` computations, phase
  records, checkpoints, lineage, and Replay ordering. Preserve the manuscript
  terminology in the section titles: `Organize questions (Canonicalization)`
  and `Compare evidence (Mismatch analysis)`. Keep the continuously numbered
  sidebar entries `6 Organize questions` and `7 Compare evidence`; point them
  to the corresponding `#organize` and `#compare` anchors in the shared
  workspace. Preserve the old route URLs as compatibility redirects.

  In the Organize section, present the canonicalization action and recorded
  settings together with counts for input active claims, total Canonical
  Questions, formally eligible, provisional, incomplete, and excluded
  questions. Add a searchable question browser showing PICO, study count,
  claim count, eligibility, code status, and exclusion reasons, with expandable
  contributing claims. Replace the current plain multi-select list for
  `Primary`, `Secondary`, `Subgroup`, and `Sensitivity` with explicit
  checkboxes, visible selected/unselected states, per-role counts, and an
  `All roles` control. Retain hierarchical rollup and the audited incomplete-
  normalization override in a clearly labeled advanced settings area.

  In the Compare section, keep comparison unavailable until Canonicalization
  has been loaded or run. Present the threshold and run action with summary
  counts for comparable and incomparable pairs, clusters, and concordant,
  conflicting, and mixed results. Add a cluster browser that exposes each
  cluster's Canonical Questions, contributing studies and claims, effect
  estimates, confidence intervals, directions, agreement result, and
  exclusions. Move the current PICO filter into the results browser so it
  filters questions and clusters without changing the computational mode.
  Place version/checkpoint provenance, effective settings, and Completion Gate
  status in the responsive right rail. Formal runs and real-checkpoint Replay
  must share the page structure; Replay keeps two user-triggered, sequential
  actions and loads the corresponding saved results at each section.
- **Post-Interface milestone — investigate Canonical Question compression and
  provisional status.** After the consolidated Interface milestone is accepted,
  audit why 1,415 active claims produced 1,262 Canonical Questions and why only
  five questions are currently formally eligible while 1,257 carry provisional
  codes. Quantify singleton versus multi-claim questions, the distribution of
  claims per question, grouping keys that prevent otherwise similar claims from
  combining, the contribution of contrast/time/subgroup/analysis distinctions,
  incomplete fields, and unresolved vocabulary proposals. Separate expected
  design behavior from vocabulary-coverage limitations, source-data quality,
  and implementation defects. Preserve the current artifacts during the audit
  and propose data or pipeline changes only after the findings are reviewed.
- **Fidelity quality check — integrate study-level feedback into Extract &
  review evidence and retain the full analysis in Explore evidence.** Keep
  `fidelity` as an independent backend phase with its own checkpoint, model
  provenance, lineage, and persisted `fidelity/map.json`. Remove the standalone
  `Check fidelity` navigation page. Present `Headline-to-full-text fidelity` as
  an optional study-level quality check in the unified Extract & review
  workspace after extraction results are available. A formal run should use an
  explicit `Run fidelity check` action because it can invoke the configured
  model and incur cost; Replay should load the frozen real artifact at the
  corresponding ordered stage and perform zero external or model calls.

  Add fidelity verdict badges and filters to the study inventory. Each expanded
  study should show the title/abstract headline, mapped full-text claims,
  structured effect/value/CI/direction, verdict, rationale, fetched/source
  status, technical notes, and links to the supporting study and claims. Use the
  persisted verdicts `supported`, `overclaim`, `unsupported`, `caveat omitted`,
  and `unjudged`, retain the study-level worst-verdict rollup, and explain the
  evaluated denominator. The quality check supplies review evidence and remains
  non-blocking for Normalization.

  In Explore evidence, provide the complete aggregate Fidelity view: evaluated
  denominator and verdict counts, study/PMID/DOI/title filters, study rows and
  expandable details, links to mapped claims and comparison clusters, effective
  judge/model, run time, cost, checkpoint, and provenance. Load the saved
  `fidelity/map.json` on every relevant page visit so results remain durable
  across requests. Add persistence, filtering, verdict-detail, empty-state,
  source-link, model-cost warning, Replay ordering and zero-call, dashboard
  integration, and responsive-layout tests.
- **Explore evidence — align the navigation and page terminology.** Use
  `Explore evidence` consistently in the sidebar, page title, Overview,
  next-step guidance, Replay, documentation, and accessibility labels. Retain
  `Evidence dashboard` as an explanatory subtitle and retain `dashboard.html`
  as the internal portable artifact name. Use `Build evidence view` before the
  artifact exists and `Refresh evidence view` when a saved artifact is already
  available.
## 2026-10-24 — Pipeline-remediation investigation and repair

Objective: reduce the machine-owned `Pipeline remediation` queue from 187 to
zero while preserving the 37 claims that require scientific judgment and the
separate normalization-governance queue.

Diagnosis:

- The 187-item queue contained 129 unsupported claims and 58 verified claims
  with incomplete minimum content.
- Cause counts were 58 supported, 58 insufficient claim content, 39 source not
  found, 29 missing supplement, and 3 qualitative evidence.
- Sixty-five unsupported claims had received a valid finding evidence anchor
  after their recorded verification call. Their stale verifier result had not
  been invalidated or rerun: 35 source-not-found, 17 missing-supplement, and 13
  insufficient-content records.
- Forty-nine verified claims lacked only an effect-measure label. Three
  grounded qualitative findings retained an obsolete unsupported status.
- The remaining records included methods or analysis-plan statements extracted
  as findings, incomplete claim content, and findings whose required source was
  unavailable.

Implemented repair policy (`claim-remediation-v1`):

- Reverify every unsupported claim whose finding anchor appeared after its
  recorded verification input.
- Recognize grounded qualitative evidence as verified.
- Infer conservative effect-measure labels from anchored result text for common
  ratio, difference, incidence-rate, proportion, absolute-risk, mean-change,
  event-count, and NNH findings.
- Assign an explicit terminal disposition to unresolved machine-owned records:
  repaired, excluded invalid claim, excluded source unavailable, or excluded
  unsupported. Terminal exclusions are omitted from formal synthesis.
- Preserve the former verification status and cause in each remediation record.
  Write a run-scoped audit receipt under `_audit/claim-remediation`.
- Save each processed claim atomically and update a running receipt after every
  item. An interrupted command resumes from the residual remediation queue.
- Report model calls, tokens, cost, and call latency in the final run receipt.

Formal-store copy acceptance:

- Real dual-model reverification processed all 187 queue items.
- Of 65 stale claims, 49 became verified and 16 remained unsupported after
  fresh source review.
- Final outcomes were 101 repaired, 73 excluded invalid claim, 12 excluded
  source unavailable, and 1 excluded unsupported.
- Operational reconciliation changed from
  `503 none + 37 human + 187 remediation + 436 governance + 143 excluded + 357 informational`
  to
  `503 none + 37 human + 0 remediation + 467 governance + 229 excluded + 427 informational`.
  Both totals equal 1,663 claims.
- An immediate second dry run targeted zero claims and made zero changes.
- Sample review caught four effect-measure inferences where the acronym `OR`
  collided with the English conjunction “or.” The rule now accepts the acronym
  only in uppercase source text or an explicit odds-ratio phrase. Three records
  resolve to risk difference and one to absolute risk; a regression test covers
  all three cases.
- The reverification used 150 successful provider calls, 549,431 prompt tokens,
  19,051 completion tokens, 568,482 total tokens, and USD 0.695669. Summed API
  latency was 369.36 seconds.
- Focused remediation, review-workload, claim-policy, and verifier acceptance:
  **44 passed**. The non-Web application suite completed with **946 passed and
  1 skipped**.

Online remediation deployment and acceptance:

- Backed up the live stores and checkpoint bundles to
  `living-evidence-data-20261025T032431Z.tar.gz` before changing code or data.
- Deployed the runtime represented by commit `955119d`. Deployment provenance
  records the verified runtime-overlay SHA-256 and the service passed its
  localhost health check.
- The live run processed all 187 remediation items. The final operational
  reconciliation is `592 none + 37 human + 0 remediation + 297 governance +
  228 excluded + 509 informational = 1,663 claims`.
- Live reverification used 150 successful provider calls, 547,195 prompt
  tokens, 18,906 completion tokens, 566,101 total tokens, and USD 0.687938.
  Summed API latency was 342.674 seconds.
- A second dry run targeted zero claims, processed zero claims, made zero model
  calls, and preserved the complete 1,663-claim reconciliation.
- Server-side HTTP acceptance confirmed Review and Normalize both display 37
  human decisions, 0 pipeline-remediation items, and 297 normalization-
  governance items. The remediation-filtered Normalize view contains 0 claims.

## 2026-10-25 — Outcome-role faceted browsing

Objective: let reviewers browse the 1,663 claims by outcome role through
multi-select checkboxes that show the contribution of every available option.

Implementation:

- Normalize exposes Primary, Secondary, Subgroup, and Sensitivity checkboxes.
  Selections use union semantics and combine with the existing text and
  normalization-status filters.
- Every checkbox displays its count after applying the current text and status
  filters. This gives reviewers the expected result contribution before they
  apply the role selection.
- Pagination preserves every selected role as a repeated query parameter.
- Claim cards display their derived role. The derivation reuses the frozen
  read-time claim-role policy already used by canonicalization and review
  queues.
- The generated evidence dashboard retains its existing role checkboxes and
  now displays the corresponding counts.

Acceptance:

- Focused role, dashboard, and Normalize-inventory tests: **28 passed**.
- Real-store acceptance reconciled exactly to 1,663 claims: 620 primary, 1,010
  secondary, 23 subgroup, and 10 sensitivity. Selecting Primary returns 620;
  selecting Primary plus Secondary returns 1,630.
- Python compilation and `git diff --check` completed successfully.
- Published commit `c7c0f44` and deployed it through the staged application
  and virtual-environment swap with automatic rollback protection.
- Live HTTP acceptance returned the same four counts, 620 Primary-filtered
  claims, and 0 pipeline-remediation claims.

## 2026-10-25 — Application sign-in and administrator-managed accounts

Objective: replace the browser-native access prompt with a friendly application
sign-in and give project administrators a visual account-management page. The
implementation reuses the proven TrialRecruit account lifecycle while fitting
Living Evidence's single-process, file-backed architecture.

Implementation:

- Account data lives in an independent SQLite database beside the stores root.
  Scientific checkpoints and exported bundles therefore exclude credentials
  and sessions.
- Passwords use salted `scrypt` hashes from the Python standard library. The
  password rule requires at least 12 characters and rejects common passwords,
  repeated-character strings, and the person's name or email.
- Browser sessions use 256-bit opaque tokens; only SHA-256 token digests are
  stored. Cookies are HTTP-only, SameSite=Lax, HTTPS-only by default, expire
  after 12 idle hours, and have a seven-day absolute lifetime.
- Failed sign-ins are throttled per account and client address. Account locks,
  session creation, password changes, account updates, and administrative
  actions have durable audit records.
- Administrators can create reviewer or administrator accounts, issue a
  one-time temporary password, reset passwords, unlock sign-in, change roles,
  and enable or disable accounts. Disabling an account and resetting its
  password end its sessions immediately. The final active administrator is
  protected from demotion or disabling.
- Temporary-password accounts are sent directly to the password-change page
  and cannot open projects until they choose a personal password.
- Reviewers share the research workflow and cannot open account management.
- CLI commands support the initial administrator bootstrap, account listing,
  and emergency password reset.
- Cross-site unsafe requests are rejected from browser fetch metadata or an
  incompatible Origin header.

Acceptance:

- Direct password-hash, authentication, throttling, unlock, and session tests
  passed.
- Process-level HTTP acceptance passed for health access, anonymous redirect,
  administrator sign-in, user-management rendering, reviewer creation,
  one-time temporary-password display, forced personal-password change,
  reviewer authorization, sign-out, and cross-site POST rejection.
- Compilation and whitespace validation passed.
- Authentication remains configuration-gated during deployment preparation.
  The production switch requires the initial administrator identity and
  password to be supplied interactively; the existing Caddy protection stays
  active through that switch.

Remaining ordered work:

1. Complete the open-access full-text recovery assessment for the remaining
   studies and implement every safely automatable retrieval route.
2. Produce a normalization-vocabulary review package showing the current
   vocabulary, proposed additions, supporting usage counts, mappings, and a
   recommended expert disposition.

### Layer and artifact tracking rule

Every future change record will identify four states: **Layer**, **Code
status**, **Live-store status**, and **Historical-bundle status**. This keeps
Interface behavior, pipeline mechanisms, mutable scientific data, and frozen
portable artifacts traceable throughout development and deployment.

Current classification:

| Work item | Layer | Code status | Live-store status | Historical-bundle status |
| --- | --- | --- | --- | --- |
| Application sign-in and administrator-managed accounts | Interface and access-control layer | Implemented, accepted, and active in production | Independent production account database created; scientific store unchanged | Credentials and sessions are excluded by design |
| Pipeline remediation | Downstream pipeline and scientific-data layer | Remediation workflow implemented and deployed | Live 1,663-claim store was remediated; machine-owned queue is 0 | The frozen formal bundle still carries the pre-remediation claim data and queue counts; regenerate a versioned bundle after the intended downstream data state is finalized |
| Full-text recovery | Downstream retrieval/extraction mechanism and scientific-data layer | Alternate licensed-location resolver implemented and deployed | Existing store remains frozen pending an authorized recovery run | Current frozen bundle retains its existing 56 verified-full-text state |
| Normalization vocabulary | Downstream normalization-governance and scientific-data layer | Expert-review package prepared | Vocabulary proposals remain pending expert disposition and versioned promotion | Current frozen bundle retains the vocabulary and proposal state from its original export |

Important downstream data TODOs:

1. Run the authorized full-text recovery workflow and propagate successful
   studies through extraction and normalization with checkpointed receipts.
2. Complete expert adjudication of the vocabulary proposal package, publish a
   versioned vocabulary delta, and rerun the affected normalization decisions.
3. Export a new versioned historical bundle after the desired remediation,
   full-text, and vocabulary states have been accepted. Its instruction file
   must summarize the scientific counts and identify its relationship to the
   earlier frozen bundle.

## 2026-10-25 — Full-text recovery assessment and alternate-location repair

Objective: account for all 53 accepted studies that lack a verified full-text
source and recover every source supported by an exact identity and explicit
open license.

Diagnosis:

- The paired regression run has 109 accepted studies, 56 verified full texts,
  and 53 unresolved studies. Every unresolved record has both PMID and DOI.
- Final dispositions are 28 closed access, 10 license ambiguous, 7 invalid
  full text, 6 OA landing page only, and 2 access denied.
- The seven invalid PMC candidates matched the expected PMID and DOI. Their
  XML packages contained citation metadata and lacked machine-readable body
  content.
- The DOI resolver selected one licensed PDF from Unpaywall. A download,
  content, or identity failure on that location ended DOI recovery even when
  Unpaywall supplied another licensed repository or publisher location.

Implementation:

- Preserve every distinct explicitly licensed Unpaywall PDF candidate in
  ranked order while retaining the historical top-level candidate fields.
- Continue through alternative candidates after not found, access denied,
  transient request failure, malformed content, empty PDF, or identity
  rejection.
- Record candidate number and candidate count on every attempt.
- Preserve explicitly licensed landing-page candidates for the manual recovery
  queue.
- Added an expert-operable recovery plan and a 53-study CSV manifest under
  `docs/reports/`.

Acceptance:

- Full-text discovery, resolution, identity, and ingestion tests: **81 passed,
  1 skipped**.
- The regression fixture verifies that an HTTP 403 from the first licensed PDF
  advances to a second licensed repository PDF and completes extraction.
- Compilation and whitespace validation passed.

Activation note:

- A fresh Unpaywall re-query sends the project's configured contact address
  with DOI requests, as required by that service. Live refresh and extraction
  will proceed after that external disclosure is confirmed interactively.

Production deployment:

- Deployed the alternate licensed-candidate resolver to the Lightsail service.
- Stored a timestamped backup of both replaced runtime files under
  `/srv/living-evidence/backups/`.
- Verified deployed files byte-for-byte against the staged repair, imported
  both modules under the `living-evidence` service account, confirmed the
  systemd service is active, and received HTTP 200 from the local service.
- Existing scientific store data remains frozen until an authorized recovery
  run is started.

## 2026-10-25 — Normalization vocabulary expert-review package

Objective: convert the active run-local proposal pool into a traceable review
queue that domain experts can use to prepare a versioned vocabulary delta.

Reconciliation:

- The proposal pool contains 1,261 records: 1,024 review-pending proposals,
  236 quarantined proposals, and one settled exact-reuse record.
- The expert queue contains the 1,260 actionable rows and excludes the settled
  reuse record.
- These rows account for 4,894 recorded proposal occurrences across 1,530
  claims and all 56 studies with extracted claims.
- The Interface's 297 normalization-governance claims are a mutually exclusive
  claim-level display category. Proposal review uses terminology proposals as
  its unit.

Implementation:

- Created an English Excel workbook with a summary sheet and a filterable
  expert-review table.
- Added occurrence, claim, and study impact counts; source labels; synonyms;
  definitions; external identifiers; candidate existing concepts; relation
  evidence; deterministic priority; and suggested action.
- Added validated drop-down fields for expert decision and approved dimension,
  plus editable approved-code, approved-label, reviewer, date, and notes fields.
- Kept expert inputs separate from frozen source evidence and deterministic
  triage suggestions.
- Added a concise review-package report under `docs/reports/`.

Acceptance:

- Reconciled 1,260 workbook rows to 1,024 review-pending plus 236 quarantined
  proposal-pool records.
- Reconciled proposal impact to 4,894 occurrences, 1,530 claims, and 56 studies.
- Workbook formula/error scan returned zero matches.
- Rendered and visually reviewed both workbook sheets.

## 2026-10-25 — Claim search and source traceability

Observed issue: the Normalize page described a general claim search while its
index covered only internal IDs, article titles, and extracted PICO labels.
PMID, DOI, and normalized PICO codes were unavailable to the search index, and
claim cards did not expose article identifiers.

Implementation:

- Expanded claim search to article title, PMID, DOI, internal study ID,
  internal claim ID, extracted PICO labels, and normalized PICO codes.
- Added an explicit `Search` button and concise field-level search guidance.
- Added linked PMID and DOI identifiers to every claim card when recorded in
  the source study.
- Added tests for PMID, DOI, normalized-code search, visible search controls,
  and source links.

Acceptance:

- Five targeted inventory and rendered-page tests passed.
- A real stored article with 12 claims was recovered identically by PMID, DOI,
  and full `https://doi.org/` URL.
- The active 109-study store records both PMID and DOI for all 109 studies.

Production deployment:

- Updated the application source and the installed virtual-environment runtime,
  preserving timestamped backups of both deployment layers.
- Restarted `living-evidence.service`; service state returned `active` and the
  local HTTP health check returned 200.
- The production GLP-1 store returned the same 12 claim cards for PMID
  `39514091` and DOI `10.1093/jncics/pkae095`.
- Production HTML contains the explicit Search button and working PubMed and
  DOI links for the recovered claims.

## 2026-10-25 — Integrated claim filters and expanded claim details

Observed issues:

- Search, normalization status, outcome-role facets, and the filter action
  appeared as separate visual controls although they operate as one combined
  filter.
- Claim cards exposed source identifiers and PICO normalization while hiding
  most of the structured extraction fields needed to distinguish estimates.

Implementation:

- Combined text search, normalization status, outcome-role checkboxes, role
  counts, and the Apply filters action in one filter panel.
- Expanded each claim card to display PMID, population, cohort and group
  sizes, matched-cohort counts, intervention, comparator, outcome, analysis
  role and population, follow-up window and time, confounding-control method,
  effect results, event information, source identifiers, and PICO codes.
- Derived displayed cohort totals only when both stored group counts are
  present. Matched-cohort fields are populated only when the recorded analysis
  population, design features, or adjustment method identifies matching.
- Preserved missing values as visible em dashes. Event counts are shown as
  recorded; the interface labels the structured event rate as pending because
  the current Claim schema stores an aggregate event count without a dedicated
  rate field or arm-specific event denominators.

Acceptance:

- Four inventory/detail tests and thirteen rendered-stage tests passed.
- The complete 1,663-claim store rendered successfully with HTTP 200 in 1.14
  seconds in the local acceptance environment.
- Real-data reconciliation found 747 claims with complete two-group cohort
  totals, 512 with complete matched-cohort totals, 1,473 with a recorded
  confounding-control method, 1,658 with effect-result content, 1,250 with a
  follow-up time, and source metadata for all 1,663 claims.

Production deployment:

- Deployed commit `dd1f969` to both the application source and installed
  virtual-environment runtime on the Lightsail host after creating a
  timestamped six-file backup under `/srv/living-evidence/backups/`.
- Restarted `living-evidence.service`; systemd returned `active` and the
  production root returned HTTP 200.
- Rendered the live GLP-1 normalization page against the 1,663-claim store and
  confirmed the integrated filter panel, Apply filters control, matched-cohort
  fields, confounding-control method, and effect-results field. The first page
  contained 25 claim cards and 111,310 bytes of rendered HTML.

## 2026-10-25 — Unified claim search and source-anchor presentation

Observed issues:

- The text-search button submitted only the search field visually, while
  normalization status and outcome roles appeared to depend on a separate
  Apply filters action.
- The outcome-role legend created an extra heading level inside the unified
  filter panel.
- PMID appeared once as a dedicated field and again under Source. The Source
  row represented article identifiers instead of the evidence location that
  supports the claim.

Implementation:

- Replaced the two visible submit actions with one `Search` button for the
  complete GET form. Every submission now combines the text query,
  normalization status, and selected outcome roles.
- Preserved the default selection of `All claims` and all four outcome roles,
  so identifier-only searches retain the existing behavior.
- Removed the visible outcome-role legend and incorporated the facet name into
  the explanatory copy while retaining an accessible fieldset label.
- Combined linked PMID and DOI values in the first identifier row.
- Replaced the final Source row with `Source anchor`, populated from the first
  validated evidence span and showing its field, section, chunk ID, character
  interval, and total number of validated anchors on the claim.
- Set the search field and normalization-status selector to equal widths within
  the claim-filter panel. Promoted the single Search action to a larger,
  dark-green primary button for clearer visual emphasis.

Acceptance:

- Seventeen inventory and rendered-stage tests passed.
- The real 1,663-claim store rendered with one Search button, zero Apply
  filters buttons, and 25 source-anchor rows on the first page.
- A combined PMID plus Primary-role query returned eight matching claim cards,
  confirming that text and facet filters are submitted together.
- Rendered-page acceptance confirmed the dedicated prominent Search-button
  class while retaining the single-submit form behavior.

Production deployment:

- Deployed commit `b11003e` to the application source and installed runtime
  after creating backup
  `/srv/living-evidence/backups/unified-search-before-b11003e-20261025T155946Z.tar.gz`.
- Restarted `living-evidence.service`; systemd returned `active` and the
  production root returned HTTP 200.
- Production acceptance confirmed one Search button, zero Apply filters
  buttons, the revised outcome-role copy, the combined PMID/DOI row, 25 source
  anchors on the first page, working PMID and DOI links, and eight results for
  the PMID `39514091` plus Primary-role combined filter.
- Deployed the equal-width controls and prominent Search-button polish from
  commit `518f695`, preserving backup
  `/srv/living-evidence/backups/filter-polish-before-518f695-20261025T161131Z.tar.gz`.
  Production HTML confirmed the equal two-column grid, the dark-green 112 by
  44 pixel minimum button treatment, and the single Search action. The service
  remained active and the production root returned HTTP 200.

## 2026-10-25 — Production activation of application authentication

Layer: **Interface and access-control**. Scientific pipeline outputs and the
historical checkpoint bundle remained unchanged during this deployment.

Deployment:

- Deployed the managed-account implementation from commit `8ba7d68` to the
  application source and installed virtual-environment runtime. A timestamped
  `auth-code-before-cb923b5-*.tar.gz` backup was retained under
  `/srv/living-evidence/backups/`.
- Created the independent account database at
  `/srv/living-evidence/auth/auth.sqlite3` with service-only write access.
  Credentials, password hashes, and sessions remain outside scientific stores
  and exported checkpoint bundles.
- Bootstrapped the initial administrator interactively and enabled application
  authentication through the systemd drop-in
  `/etc/systemd/system/living-evidence.service.d/auth.conf`.
- Set HTTPS-only session cookies and retained the application on
  `127.0.0.1:8010` behind Caddy.
- Removed Living Evidence's temporary Caddy Basic Auth after application-login
  acceptance. The previous Caddyfile remains available at
  `/home/ubuntu/apps/trialrecruit-proxy/Caddyfile.before-app-auth-20261025T184908Z`.
- Recreated the Caddy container so its single-file bind mount loaded the new
  configuration. The prior stopped container is retained as
  `trialrecruit-caddy-before-app-auth` for rollback.

Production acceptance:

- Anonymous Living Evidence root returned HTTP 303 to the application login;
  `/login` returned HTTP 200 and no `WWW-Authenticate` header.
- Administrator sign-in succeeded. The Users page displayed the active
  administrator and the controls for creating reviewer or administrator
  accounts, changing roles, resetting passwords, unlocking, and disabling
  accounts.
- The imported GLP-1 project remained intact with 109 studies and 1,663
  extracted claims. Normalization was recorded as run and awaiting completion-
  gate review; the generated evidence dashboard remained available.
- TrialRecruit continued to return HTTP 200 through its existing route.

Artifact states:

| Artifact | State after activation |
| --- | --- |
| Authentication code | Deployed and active in production |
| Account database | Created independently under `/srv/living-evidence/auth/` |
| Live scientific store | Unchanged; 109 studies and 1,663 claims verified |
| Historical checkpoint bundle | Unchanged; contains no credentials or sessions |
| TrialRecruit deployment | Unchanged and reachable |

### Shared collaboration semantics

- Every authenticated account reads the same configured `stores_root` and
  therefore sees the same project library, scientific records, phase state,
  review decisions, generated resources, and checkpoint catalog.
- Reviewers and administrators collaborate on the same GLP-1 project state.
  The administrator role adds account-management authority; it does not create
  a separate scientific workspace.
- Saved review and workflow changes become the shared project state for the
  next authenticated user.
- The current file-backed store does not provide object-level edit locking.
  Review assignments should avoid simultaneous saves to the same claim until
  conflict detection or claim-level locking is implemented.

### Login password visibility control

- Added an accessible `Show password` checkbox to the application sign-in
  page. It changes the existing password field between concealed and visible
  text while preserving browser password-manager metadata.
- Added a visible `Back to projects` action at the top of the administrator
  Users page so account management has a direct return path to the shared
  project library.
- The full account and sign-in regression suite passed: **8 tests passed**.

## 2026-10-25 — Vocabulary triage refinement and BioPortal evidence

Status: **paused at a stable review-package boundary**. The active published
vocabulary and frozen normalization checkpoint remain unchanged.

### Motivation

The first expert workbook placed more than one thousand proposals in a broad
manual-review queue. Inspection showed that this queue combined scientific
vocabulary decisions with pipeline collisions, duplicate proposals,
structured expressions, data-source names, and low-frequency run-local terms.
The refinement assigns each task to an operational queue and keeps the full
proposal provenance available for audit.

### BioPortal evidence work

- Reused all **2,528** recorded BioPortal lookups from the paired normalization
  run.
- Dereferenced **1,025** unique historical ontology identifiers to retain
  preferred labels, synonyms, definitions, ontology acronyms, and verified
  external identifiers.
- Added conservative formatting canonicalization for case, Unicode dash
  variants, whitespace, and simple punctuation. Numbers and comparison symbols
  remain part of the equality test.
- Classified exact and formatting-equivalent BioPortal evidence separately
  from broader related-search evidence.
- Added resumable evidence enrichment in
  `tools/normalize/vocab_review_enrichment.py` and retained the evidence cache
  as `bioportal-vocabulary-review-evidence.json`.

### Deterministic triage

Added `tools/normalize/vocab_review_triage.py`. It assigns every proposal to
one mutually exclusive queue without modifying the official vocabulary.
Routing precedence covers grounded mappings, pipeline conflicts, deterministic
duplicates, data-source registry entries, structured expressions, frequent
expert candidates, and low-frequency run-local terms.

| Operational queue | Records | Intended owner/action |
| --- | ---: | --- |
| Auto-resolved grounded mapping | 121 | Retain grounded local/BioPortal mapping receipt |
| Expert priority review | 53 | Domain expert approval, rejection, or redirection |
| Pipeline remediation | 236 | Engineering resolves quarantine and collision states |
| Automatic duplicate merge | 1 | Deterministic provenance-preserving consolidation |
| Structured-expression reprocessing | 595 | Decompose atomic concepts and structured qualifiers |
| Data-source registry | 36 | Data-governance review against a source registry |
| Run-local provisional term | 219 | Retain locally until evidence or frequency increases |
| **Total** | **1,261** | Complete proposal pool |

The expert-priority queue now contains **53 records**, or **4.2%** of the
proposal pool. The publication-review frequency threshold is five recorded
occurrences. The 1,261 proposal records contain 4,895 recorded occurrences.

### Review workbook and artifacts

Regenerated the English review workbook with six worksheets:

1. `Summary` — queue counts, controls, and workflow;
2. `Expert Priority` — the 53 candidates requiring scientific judgment;
3. `Auto-resolved` — 121 grounded mapping receipts;
4. `Internal Actions` — pipeline, duplicate, structured-expression, and
   data-source work;
5. `Provisional Terms` — 219 low-frequency run-local concepts;
6. `Audit Details` — all 1,261 records with source and BioPortal provenance.

Outputs:

- `outputs/normalization-vocabulary-review-20261025/glp1-cancer-normalization-vocabulary-expert-review-20261025.xlsx`
- `outputs/normalization-vocabulary-review-20261025/vocabulary-review-triage.json`
- `outputs/normalization-vocabulary-review-20261025/bioportal-vocabulary-review-evidence.json`
- `docs/reports/glp1-cancer-normalization-vocabulary-expert-review-20261025.md`

### Acceptance

- All 1,261 proposal records were assigned once; category counts reconcile to
  the source total.
- Saved-workbook verification confirmed six expected worksheets and exact row
  counts: Summary 22, Expert Priority 56, Auto-resolved 124, Internal Actions
  871, Provisional Terms 222, and Audit Details 1,262 including headers and
  explanatory rows.
- Workbook formula/error scan returned zero matches.
- Visual review passed for all six worksheets.
- Targeted BioPortal, enrichment, and triage tests: **26 passed**.
- Normalization, vocabulary, BioPortal, crosswalk, semantic, and governance
  regression suite: **170 passed**.
- `git diff --check` passed.

### Handoff boundary

Vocabulary work stops at the reviewed triage-package stage. Future work can
start with the 53-row `Expert Priority` sheet, process the internal action
queues, then generate and validate a versioned vocabulary delta. The official
vocabulary remains frozen until those decisions are complete and an explicit
publication step is authorized.

## 2026-10-25 — Side-conversation closure audit

This audit records the additional operational facts discussed during the
temporary side conversation and points future work to the maintained records.

### Authentication state

- Application authentication is active in production. Anonymous access routes
  to the application login page.
- The administrator can open the Users page to create reviewer or
  administrator accounts, reset passwords, unlock accounts, change roles, and
  disable accounts.
- The account database is separate from scientific stores and checkpoint
  bundles. Reviewer and administrator accounts share the same configured
  scientific project library.
- The detailed implementation and production acceptance record begins under
  `Production activation of application authentication` in this Runbook.

### Full-text recovery state

- The alternate licensed-location resolver is implemented, tested, and active
  in production.
- The existing 109-study scientific store remains frozen with 56 verified
  full-text studies and 53 studies requiring full-text recovery.
- A fresh authorized recovery run remains pending. It will query Unpaywall
  with the configured project contact address, try all distinct licensed
  locations, identity-check recovered content, and propagate successful
  studies through checkpointed extraction and normalization.
- The maintained recovery plan is
  `docs/reports/glp1-cancer-fulltext-recovery-plan-20261025.md`.

### Configuration and secret boundary

- Source control contains `config.example.json` as the configuration template.
- Local development uses a Git-ignored repository-root `config.json`.
- Production uses `/etc/living-evidence/config.json`, read by the systemd
  service through the explicit `--config` argument. File permissions restrict
  it to the service context.
- OpenRouter, BioPortal, NCBI, and contact-address values remain runtime
  configuration. Checkpoint bundles exclude `config.json`, credentials,
  sessions, and other sensitive configuration paths.
- The repository checkout serves as the code mirror and deployment source;
  runtime secrets remain in their local or server configuration location.

### Vocabulary state

- The completed side-conversation vocabulary work is recorded immediately
  above under `Vocabulary triage refinement and BioPortal evidence`.
- The review workbook now assigns 53 proposals to expert priority review and
  preserves all 1,261 proposals across seven operational queues.
- The active vocabulary remains frozen. Expert decisions and internal action
  completion precede generation of a versioned vocabulary delta.

## 2026-10-26 — Incremental normalization and grounded vocabulary release

### Incremental normalization control

Added a claim-selection boundary to `run_normalize` and the CLI. A caller can
provide repeated `--claim-id` values or a newline-delimited/JSON-array
`--claim-id-file`. The run processes only the selected active claims while the
normalization completion gate evaluates the complete active claim set. The gate
also carries unresolved proposal obligations forward from earlier proposal
pools.

This control supports the next production run for the newly extracted claims
without repeating the full historic normalization workload. The implementation
does not make external calls during deployment or vocabulary publication.

### Grounded vocabulary publication

Reviewed all 121 records in the prior `Auto-resolved` queue through a stricter
publication preflight. The preflight checks source-delta identity, external-id
ambiguity, within-dimension code and alias collisions, role-specific
cross-dimension collisions, observed-source aliases, and publication
provenance.

| Result | Records |
| --- | ---: |
| Published | 111 |
| Existing local reuse | 1 |
| Grounded merge | 1 |
| Deferred | 8 |

Activated vocabulary release
`vocab-2026-10-26-grounded-960923b53b1f` with fingerprint
`960923b53b1f74453c6ab3e318fe623dd528af4338031bdc1ace9be5296d6cf9`.
The active inventory increased from 294 to 405 entries. The 53 expert-priority
records remain pending.

Artifacts:

- `outputs/normalization-vocabulary-review-20261026/grounded-vocabulary-publication-package.json`
- `docs/reports/glp1-cancer-grounded-vocabulary-release-20261026.md`

### Acceptance

- Incremental normalization and CLI regression suite: 108 passed.
- Grounded publication-package tests: passed.
- Publication dry-run: 111 published, zero rejected, zero skipped.
- Atomic release activation and vocabulary fingerprint verification: passed.
- New within-dimension deterministic alias collisions: zero; the three
  pre-existing GLP-1RA-type confounder alias collisions remain unchanged.

## 2026-10-26 — Run-local provisional vocabulary overlay

Implemented a normalization refinement that combines call reuse with vocabulary
governance. During one logical normalization run, an admitted provisional
proposal may supply a temporary, dimension-specific exact-match overlay. Later
field values can reuse that proposal when their normalized source label,
preferred label, or an unambiguous proposed synonym matches the overlay. Every
reuse retains the same proposal ID, occurrence provenance, and semantic-review
obligation.

The overlay exists for the current logical run and its repair/resume attempts.
At technical completion, its records remain in the proposal-review pool and do
not enter the shared vocabulary. A later independent run can use those terms
only after review and publication in a versioned vocabulary release.

The completed design combines three controls:

- the semantic cache avoids repeated model calls for the same normalized label
  and dimension during one run;
- the run-scoped proposal pool consolidates identical or safely equivalent
  model proposals and preserves every occurrence for review.
- the run-local overlay performs a pre-model lookup against unambiguous aliases
  from already admitted provisional proposals.

The overlay uses exact normalized matching, remains dimension-specific, and
falls through to the configured resolver when an alias is ambiguous. Reused
fields carry the same proposal ID and the explicit disposition
`run_local_provisional_match`. The normalization completion gate retains the
semantic-review obligation until publication or explicit adjudication. Run
results report overlay hits, avoided calls, ambiguous misses, and the normal
proposal-pool provenance.

Acceptance: 56 focused governance/resilience tests and 226 normalization,
vocabulary, and CLI tests passed. The next production incremental run will
measure observed overlay reuse and external-call savings on the 27 active new
claims.

### Production preflight correction

The first 27-claim production attempt was retained as a diagnostic snapshot and
excluded from the formal store. It demonstrated 117 run-local overlay hits and
71 semantic-cache hits, with 36 reachable BioPortal lookups and no backend or
persistence failure. OpenRouter usage for this diagnostic attempt was
US$0.284595.

Preflight review identified two deployment-boundary defects:

- the installed CLI resolved a site-packages-relative empty vocabulary instead
  of the active versioned repository vocabulary;
- the selected-claim attempt inherited an incomplete work ledger created by an
  earlier full-store normalization run.

The formal store was restored from the complete pre-attempt backup. Vocabulary
discovery now supports an explicit deployment path and application-checkout
discovery. The CLI exposes `--vocab-root`. Normalization work identity now
includes its scope and the sorted selected claim IDs, preserving resume for the
same batch while separating incremental and full-store ledgers. Regression
tests cover both isolation and same-batch resume behavior.

The first invocation after this correction stopped during module import because
the service account could not stat a current-working-directory vocabulary
candidate under `/home/ubuntu`. No claim processing or external model call had
started. Discovery now skips inaccessible candidates, and the production CLI
runner starts in `/srv/living-evidence/app` to make its deployment context
explicit.

### Incremental production result

The corrected production run `normalize-20261027T020247Z-6182955d` processed
the 27 active claims from study `s_8814969efd` against vocabulary release
`vocab-2026-10-26-grounded-960923b53b1f`. The store retained 1,415 active
claims. Hash acceptance confirmed that all 27 selected claims changed and all
1,388 unselected claims remained byte-identical. No claim was added or removed.

| Measure | Result |
| --- | ---: |
| Fields attempted | 357 |
| Frozen-vocabulary matches | 84 |
| Normalizer matches | 190 |
| Run-local overlay hits / avoided calls | 62 |
| Semantic-cache hits / avoided calls | 155 |
| New proposal occurrences | 19 |
| Unreachable / circuit-open / retry failure | 0 / 0 / 0 |
| Pending / persistence failure | 0 / 0 |
| BioPortal attempted / reachable | 56 / 56 |
| BioPortal grounded to local vocabulary | 17 |
| BioPortal no-overlap routed to LLM fallback | 39 |

The run took 2 minutes 12.61 seconds and reached 613,972 KiB maximum resident
memory. OpenRouter key usage increased by US$0.487017 over the run window. The
new run-local pool contains 21 records: 17 review-pending and four quarantined,
with complete occurrence accounting.

The all-store Completion Gate initially reported 6,062 of 9,880 proposal
references as unresolved, spanning 1,660 distinct proposal IDs. The new
27-claim run did not create or spread this condition; its own ledger has zero
pending fields and the hash audit found zero changes outside the selected
claims. A subsequent read-only recovery audit identified the principal cause
as journal discovery and is recorded below. Canonicalization remains paused
until the audited recovery is applied and revalidated. The acceptance summary is stored at
`_audit/incremental-normalization/2026-10-26-cf690ec-acceptance-summary.json`
inside the production store and normalize checkpoint `v2`.

## 2026-10-26 — Proposal-lineage recovery audit

The read-only audit traced all 6,062 Completion Gate failures across compacted
proposal pools, append-only proposal journals, raw and curated claim layers,
checkpoints, the original import bundle, and 154 historical workspace pool
artifacts.

Two valid production JSONL journals contain the original records for 1,655 of
the 1,660 reported proposal IDs. These exact records cover 6,057 references;
all journal lines parsed successfully and repeated versions have consistent
semantic content. The integrity and pending-proposal readers currently scan
compacted `*.json` pools and omit journal-only `*.jsonl` pools, which explains
the large false-orphan count.

Five curated references remain outside those journals. Four can be relinked to
dimension-and-code-identical records already present under their raw claim's
earlier proposal ID. One updated population code requires an explicitly marked
`review_pending` recovery record. The audited plan projects zero orphan
references after journal replay, four targeted relinks, and one documented
reconstruction. The process will preserve 1,568 recovered `review_pending` and
87 recovered `quarantined` proposal states for subsequent semantic review.

Production data remained unchanged during this audit. The full report is
`docs/reports/glp1-cancer-proposal-lineage-recovery-audit-20261026.md`.

## 2026-10-26 — Proposal-lineage recovery and acceptance

Applied `proposal-lineage-recovery-v1` after creating a checksummed full-store
backup. The recovery replays crash-safe proposal journals, materializes the
records needed by active claims, performs four exact proposal-ID relinks, and
adds one explicitly marked `review_pending` reconstruction. Three claim files
changed only in `proposal_refs`.

The first strict dry-run exposed a historical compatibility detail: 194 active
references retained a quarantined proposal's original entry code while the
journal also retained its isolated quarantine code. The lineage reader now
recognizes both codes as references to the same quarantined proposal. Their
semantic-review status remains active. The final dry-run reported zero
ambiguities and was applied.

Acceptance:

- 9,880 proposal references checked; zero orphans;
- 1,415 active claims before and after;
- active scientific-field fingerprint unchanged at
  `8eb94d86579ed480974dafe2eaeb834801a24efbbe7f38f4c4aff5de79a13c7b`;
- vocabulary fingerprint and original proposal-journal hashes unchanged;
- normalization technical completion passed;
- 2,244 active proposal IDs remain review-pending or quarantined;
- 1,314 protocol-specific claims remain synthesis-blocked pending semantic
  adjudication;
- immutable recovery checkpoint created as `normalize/v3`;
- 114 focused regression tests passed.

The pre-recovery archive is
`/srv/living-evidence/backups/glp1-cancer-imported-pre-lineage-recovery-20261026.tar.gz`,
486 MB compressed, with SHA-256
`0250c0f980f13c6c9df2f3288f68435f3103638d33dbf887f9a73e1a2a254141`.

## 2026-10-26 — Existing-vocabulary deterministic reconciliation

Completed the first post-recovery semantic-governance stage against the active
405-term vocabulary release. The operation assessed 2,467 proposal IDs and
automatically resolved 491 proposals with one exact code/label/synonym target.
This removed 3,744 proposal references from 863 active claims. Sixty-five
ambiguous proposals, 280 quarantined proposals, and 1,631 unmatched proposals
remain available for subsequent processing.

Pending active proposal IDs decreased from 2,244 to 1,945. The number of
protocol-specific claims requiring semantic adjudication remains 1,314 because
each affected claim retains at least one unresolved core PICO proposal.

Independent acceptance compared the live store with `normalize/v3`: all 1,415
active claim names and source/scientific payload hashes matched, the aggregate
source fingerprint remained
`d87bdf49f6981aae2e472e82f20e31363225ccdf3f0c0f762979ac2591c31662`,
and the vocabulary fingerprint remained unchanged. Proposal integrity passed
for all 6,136 remaining references with zero orphans. The accepted result is
checkpoint `normalize/v4`; the detailed report is
`docs/reports/glp1-cancer-existing-vocabulary-reconciliation-20261026.md`.

## 2026-10-27 — Active proposal triage and expert-review handoff

Completed the remaining deterministic vocabulary-governance preparation after
existing-vocabulary reuse, duplicate consolidation, and BioPortal crosswalk
reconciliation. A production snapshot froze 1,703 active proposal IDs carrying
6,050 active claim references. Triage now reads `active_reference_counts`
directly; historical occurrences remain available for provenance and no longer
inflate the current workload totals.

The current queues contain 142 expert-priority records, 32 auto-resolved
records, 12 deterministic duplicate merges, 59 data-source registry items, 752
structured-reprocessing items, 426 run-local provisional terms, and 280
pipeline-remediation items. The expert workbook was generated with controlled
decision fields and full audit linkage at
`outputs/normalization-vocabulary-review-20261027/glp1-cancer-normalization-vocabulary-expert-review-20261027.xlsx`.

The shared 405-term vocabulary remains frozen while the 142 scientific
decisions are pending. Formal synthesis remains held by the semantic Completion
Gate. The production scientific claim payload and vocabulary fingerprint are
unchanged.

## 2026-10-27 — Canonicalization and clustering problem repair

Implemented and deployed the software corrections for SYN-001, SYN-002, and
SYN-003 before running the downstream data stages.

- Canonical questions now separate code validation, required-field
  completeness, and formal-synthesis eligibility. Exclusion reasons are stored
  explicitly and legacy nodes receive safe derived values.
- Pairwise distance treats an unknown required P/I/C/O facet as incomparable.
  Formal clustering uses only formally eligible questions and reports excluded
  questions with their reasons.
- Effect direction uses a controlled measure/null/scale/orientation registry.
  Confidence intervals containing the null are uncertain; unknown measures
  remain indeterminate.

Forty-five focused synthesis tests passed. The complete Windows suite produced
1,109 passes and one skip; one filesystem-safety test stopped before application
code because the host account lacks Windows directory-symlink privilege. The
production service restarted successfully and passed local and public login
health checks.

The production store currently has no materialized canonical questions or
cluster artifact. The code repair is complete. Actual canonicalization and
clustering will run after expert vocabulary decisions are published and the
normalization Completion Gate is recomputed. The detailed status is recorded in
`docs/reports/glp1-cancer-vocabulary-governance-and-synthesis-readiness-20261027.md`.

## 2026-10-27 — Downstream integration run

Completed the repaired downstream stages on the production GLP-1 cancer store.
The run used an explicit incomplete-normalization override and retained the
Completion Gate exclusions in every downstream artifact. A checksummed
full-store backup was created before execution at
`/srv/living-evidence/backups/glp1-cancer-imported-pre-downstream-20261027.tar.gz`.
The compressed archive is 968 MB and has SHA-256
`4629c6580f5c91c5a58340e70cf87c75e944673501af11462ded62c4365296ac`.

Canonicalization created `canonicalize/v1` with 1,262 canonical questions:
five are formally eligible, 1,257 contain provisional codes, and 36 are
incomplete. The artifact covers 1,059 quantitative and 356 narrative claims and
carries the visible watermark `INCOMPLETE NORMALIZATION — EXCLUSIONS APPLY`.

Mismatch analysis created `mismatch/v1` with ten comparable pairs and five
formal clusters. It retained all 1,257 formal-synthesis exclusions. The
mismatch-map SHA-256 is
`2085edffed1b12899d16521b4872aedbe25dd83f3924304176dd99544f6fe079`.

Fidelity analysis created `fidelity/v1` for all 109 studies using
`anthropic/claude-sonnet-4.6`. Results were seven supported, six overclaim,
17 unsupported, 26 caveat omitted, and 53 unjudged because those studies had no
full-text claims to compare. The run took 1,116.81 seconds. The fidelity-map
SHA-256 is
`75cc600ce95f337a24521dbb977668ac2683c74b3f47c08d61051231bcb8ae6a`.

The production dashboard contains 1,262 questions, five clusters, ten pairs,
and 109 study-level fidelity results. Its SHA-256 is
`961def3f9542131ead5c84a3ab3504606eb9b875ddcf43c2d2e0558fe70bc006`.
The sidebar `Explore evidence` entry now opens the generated dashboard.

Two implementation defects were found and repaired during this run. Commit
`34228ee` preserves formal clustering exclusions in the mismatch artifact.
Commit `113ee9e` records the effective default fidelity model in provenance.

## 2026-10-27 — Offline full-pipeline demo and deployment

Added a deterministic full-pipeline demo in commit `26bb1c4`. Each invocation
creates an isolated synthetic project and advances it through retrieval,
screening, extraction, normalization, canonicalization, mismatch analysis,
fidelity assessment, and dashboard generation. The demo performs zero external
requests and zero model calls. Project pages display the banner
`DEMO · SYNTHETIC DATA`.

The reference demo contains five retrieval records, four accepted studies, six
claims, three canonical questions, ten pairwise comparison records, two
clusters, four fidelity results, seven checkpoints, and one self-contained
dashboard. A `demo-manifest.json` receipt records its deterministic inputs and
outputs.

The feature is deployed to the AWS production service. A fixed project named
`Living Evidence Full Demo` is available alongside the existing project. A
server-side page audit returned HTTP 200 for the home, overview, find, extract,
normalize, canonicalize, mismatch, fidelity, and dashboard routes. The audit
also confirmed the demo banner, six displayed claims, three dashboard
questions, and a complete workflow state.

## 2026-10-27 — Final post-dashboard checkpoint bundle

Created `fidelity/v3` after dashboard generation so the immutable snapshot
contains the complete current store, including normalized claims, canonical
questions, mismatch and clustering outputs, fidelity results, and the generated
dashboard. Its checkpoint receipt records the incomplete semantic Completion
Gate and the provisional downstream watermark.

The validated handoff artifact is
`checkpoint-bundles/glp1-cancer-fidelity-v3-haoran-20261027-bundle.lecp.zip`.
It contains 11,915 payload files and 868,221,829 uncompressed payload bytes.
The compressed archive is 146,847,871 bytes. Its archive SHA-256 is
`4fb8db92f112d4b7a1cfd21818e58bd3b1d17491237190916c97012ef6fe1ac0`.
Independent inspection verified every per-file checksum, the aggregate payload
checksum, the protocol identity, the extraction schema, and the embedded
English instruction. The bundle is compatible for import and recommends
resuming at normalization because 1,314 protocol-specific claims still require
semantic proposal adjudication.

## 2026-10-27 — Real-checkpoint guided demo redesign

Reworked the browser demo into a guided replay of the frozen production
checkpoint. A newly created replay project contains the saved protocol and
query while every workflow stage begins pending. Each stage action copies the
corresponding recorded artifacts into the isolated replay store and exposes the
next stage. The sequence is Find and screen, Extract, Normalize, Canonicalize,
Mismatch, Fidelity, and Dashboard.

The replay source selector prefers the completed GLP-1 cancer project and its
active immutable fidelity checkpoint. It requires real studies, claims, and a
generated dashboard. Source paths remain constrained to the configured stores
root. The replay performs zero external requests and zero model calls, records
the source project and checkpoint in state and `demo-manifest.json`, and writes
one lineage event for each loaded stage. The interface identifies these
projects as `DEMO · REAL CHECKPOINT REPLAY` and reports the most recently loaded
stage.

The replay copies real structured study, screening, claim, normalization,
canonical-question, comparison, fidelity, and dashboard artifacts. Full-text
source files remain in the frozen source checkpoint, which keeps each replay
project compact while preserving the real structured evidence shown by the
interface. The earlier synthetic demo builder remains available for legacy
offline tests and is labeled separately.

Acceptance included an out-of-order stage rejection, protocol-only initial
state, stage-by-stage artifact visibility, final dashboard availability, source
lineage, and zero-call receipts. The complete offline suite passed 1,112 tests
with one skip. One existing Windows directory-symlink security test was
deselected because the host account lacks symlink creation privilege; its
application code was unchanged. The home-page layout refinements remain in the
deferred Interface polish backlog.

The redesign was deployed to AWS from commit `94875f9` after saving the prior
application package as
`/srv/living-evidence/backups/app-code-pre-demo-replay-94875f9.tar.gz`. The
production replay source resolved to `GLP-1 Cancer Imported Checkpoint` at
`fidelity/v3`. A complete isolated replay loaded 109 study records, 1,699 saved
claim files, 1,262 canonical questions, and the recorded dashboard. It blocked
an out-of-order Extract action and recorded zero external requests and zero
model calls. The retained project `living-evidence-real-replay-demo` remains at
the initial Protocol-only state for browser review.

## 2026-10-27 — Consolidated interface redesign, local acceptance

Implemented the approved eight-step research workflow on branch
`extract-review-unified-workspace-20261027` from the frozen baseline commit
`d58bbb1`. The rollback tag is `pre-extract-review-merge-20261027`.

The browser now presents one continuous sequence: Define the question, Find &
screen, Extract & review evidence, Normalize terms, Review vocabulary,
Organize questions, Compare evidence, and Explore evidence. Extract, claim
review, and study fidelity share one evidence workspace. Canonicalization and
mismatch analysis share one synthesis workspace. Explore evidence presents
overview, comparisons, canonical questions, study fidelity, and advanced
distance results. Technical phase keys remain available in the detailed status
table and provenance records.

Replay projects keep the same controls and labels as formal projects. Each
action loads the corresponding frozen real checkpoint artifact, validates the
recorded stage settings, enforces stage order, and records source lineage.
Normalization codes remain hidden until the Normalize replay action. The
dashboard becomes available after the final recorded stage.

Added a governed Vocabulary Review page with proposal inventory, active claim
reference counts, search and dimension filters, reviewer-attributed draft
decisions, expert-review package export, release preview, collision checks,
atomic publication, Completion Gate refresh, and a publication receipt.
`Publish` and `Reject` decisions participate in the current automated release.
Mapping, alias, merge, dimension correction, split, quarantine, and defer
decisions are retained as reviewer drafts for the next governance iteration.

Additional corrections include executable-query recovery separate from the
saved cohort identifier, imported normalization-metric precedence, richer
study and claim identifiers, integrated outcome-role filters, active-claim
counts, replay provenance in version panels, and recognition of technical
normalization completion when semantic governance still blocks synthesis.

Local acceptance results:

- 1,019 pure and non-browser tests passed, one environment-dependent test was
  skipped, and one `TestClient` route test was deselected because of the local
  dependency deadlock described below;
- replay configuration guards and the complete ordered stage sequence passed;
- vocabulary release preview preserved the vocabulary and recorded reviewer
  attribution;
- all 28 Web templates and two generated-tool templates compiled;
- Python byte compilation and `git diff --check` passed;
- real Uvicorn requests returned HTTP 200 for health, home, overview, Find,
  Extract & Review, Normalize, Vocabulary Review, Synthesis, and Explore.

The Starlette `TestClient` blocks under the current Windows dependency
combination. Real Uvicorn HTTP requests provide the browser-route acceptance
for this iteration. At this checkpoint, production deployment remained
pending. The deployment procedure starts with a checksummed backup of application code, configuration,
the active store, review decisions, and the user database, followed by a
documented rollback point.

## 2026-10-27 — Consolidated interface production deployment

Deployed the consolidated interface to the Lightsail production service after
creating a stopped-service consistency backup of the application, active GLP-1
cancer store, review records, configuration, and user database. The archive is
`/srv/living-evidence/backups/living-evidence-pre-d2bbb31-20261027T211556Z.tar.gz`,
is approximately 1.6 GB, and has SHA-256
`598ccef55e41a1c96432f8dfde1da3bc60f63a31520f9f60bebcea8d7782246e`.

The deployment used immutable release directories and an atomic application
symlink. Two safety checks exercised the rollback path before the accepted
release: the first identified root-owned virtual-environment entry points, and
the second identified the need for a bounded service-readiness wait. Both
attempts restored the prior application and returned the production health
endpoint to HTTP 200.

The first full production-data page audit then identified a legacy vocabulary
draft schema in which some decisions had no structured `entry` object. Commit
`d4109f9` adds safe legacy rendering and a focused regression case. The full
non-browser suite again passed 1,019 tests with one environment-dependent skip
and one locally deadlocked `TestClient` route deselected.

The accepted production release is
`/srv/living-evidence/releases/d4109f9456c2988a67d3344ee663678797513436`.
Its uploaded source archive has SHA-256
`dc85a4173a543e1c58ee64a46ed3d2c05f0e1797e87f59d199899b704db2838c`.
The service readiness check passed, the public health endpoint returned 200,
and an unauthenticated request to the public root returned the expected 303
login redirect. A separate read-only Uvicorn audit against the production
store returned HTTP 200 for home, overview, Find, Extract & Review, Normalize,
Vocabulary Review, Synthesis, and Explore. Content assertions confirmed the
new workflow labels on the integrated pages.

## 2026-10-27 — Round-two project-state and navigation repair

The production comparison between `GLP-1 Cancer Imported Checkpoint` and the
real-checkpoint Replay Demo identified a ledger-to-artifact mismatch. The main
store contained 109 studies, 1,415 curated Claims, 1,262 Canonical Questions,
mismatch and fidelity outputs, and a generated dashboard. Its ledger retained
`pending` Find phases and `blocked` Extract/Normalize states from small repair
runs. The interface trusted those stale states and hid the materialized
results. Replay appeared complete because each replay action records the
loaded phase as `done`.

This repair adds artifact-backed effective phase status and an auditable
ledger-reconciliation service. Reconciliation updates phase metadata and
normalization summary counts, records a lineage event, and leaves studies,
Claims, vocabularies, questions, comparisons, fidelity results, and dashboard
content unchanged. Protocol invalidation remains authoritative after a
protocol revision.

The interface now exposes imported extraction results when Claims exist,
labels Replay controls as zero-call local artifact loads, combines Organize
and Compare into one `Synthesize evidence` navigation item, aligns steps 4–7,
and constrains version panels to the right rail. Parsed study and Claim
inventories are cached by the store-state revision, and synthesis reuses one
Claim load within each request.

Local acceptance completed with 1,118 passed tests, one expected skip, and one
Windows symlink-privilege test deselected. The focused materialized-state tests
also confirm that reconciliation leaves Claim bytes unchanged. Production
deployment and the one-time main-store reconciliation follow a fresh backup.

Production was backed up to
`/srv/living-evidence/backups/living-evidence-pre-e0063f8-20261027T-round2.tar.gz`
(1,670,699,291 bytes; SHA-256
`e3ceaf49d5b97d30b73acd5f85ffce7ac99aa5e7fed492511afd997ba7198d85`).
Commit `e0063f87561059ab16d81292e42552de021d4b33` was deployed as release
`/srv/living-evidence/releases/e0063f87561059ab16d81292e42552de021d4b33`.
The service health check passed after the atomic release switch.

The dry reconciliation identified the expected ledger repairs for Find,
Digest, Judge, Gate, Extract, Normalize, Aggregate, and Dashboard. The audited
receipt was then saved once. The resulting ledger records 56 extracted studies,
56 studies with Claims, 1,415 active Claims, and 53 studies needing full text.
Normalization records 5,624 coded field instances, 424 proposed concepts, no
missing field instances, and 1,314 Claims still requiring semantic review. The
normalization technical run is complete; its scientific completion gate remains
open for that semantic-review workload.

A read-only ASGI audit of the deployed stores returned HTTP 200 for the main
Overview, Find, Extract, Normalize, Synthesize, and Dashboard pages. Assertions
confirmed 109 accepted studies, 1,415 active Claims, 1,262 Canonical Questions,
the imported-extraction heading, the absence of a stale Normalize recommendation,
and an available Dashboard. The same audit confirmed the real-checkpoint banner
and zero-external-request disclosure on both Replay stores. First-pass server
rendering ranged from 0.129 seconds for Dashboard to 1.189 seconds for the
1.98 MB Extract page.

### Right-rail readability follow-up

The fixed three-column table introduced during overflow containment compressed
ordinary right-rail text into narrow vertical strips. The version panel now uses
two natural-width columns. Version restore controls sit below the corresponding
active-version description, ordinary phrases wrap at normal boundaries, and
only long checkpoint identifiers receive emergency character wrapping. Template
rendering and webapp compilation passed locally. Commit `b07a95e1868a7ea7c801378dcc8d33d82eadf27d`
was deployed as the active release, followed by a successful health check and
read-only HTTP 200 audits of the main and Replay project pages.

The Extract & Review Evidence version panel was subsequently made read-only.
It continues to disclose the active Extract and upstream Find versions while
omitting per-row restore selectors and version-switch actions. Version selection
will be consolidated into a future unified checkpoint-loading workflow. Commit
`c52c39574cbc8dec9cda94d42c37b432efdf85f7` was deployed, and the production
Extract page passed a read-only assertion confirming that the current version is
visible and restore controls are absent.

The Extract results list now uses study-level disclosure panels. Each collapsed
row shows the article title, source identifier, active-Claim count, and human-
decision count. Opening the row reveals its PubMed/DOI links and Claim-level
details; each Claim retains its own field-level disclosure. Commit
`9eec167259e97ea17564e75c0d956771dde156af` was deployed and the production
Extract page passed assertions for the collapsed study structure, 1,415 active
Claims, read-only version provenance, and HTTP 200 response.

The integrated stage now presents `Extract evidence` and `Review evidence` as
adjacent workspace tabs. Extract contains the run control, article/Claim browser,
and full-text recovery control. Review contains the human-decision workspace,
review import control, and fidelity check. Direct `#review`, `#fidelity`, and
`#imported-review` links activate the Review workspace. A fixed Back-to-top
control appears after the internal content pane has scrolled 500 pixels and
smoothly returns that pane to its origin. Commit
`84062ff3c11051ab8e6a7f727b0cb72a07c56328` was deployed; production assertions
confirmed both tab panels, the scroll control, the collapsed study list, 1,415
active Claims, and HTTP 200 response.

The combined stage header and both workspace tabs now report separate Extract
and Review statuses. Extract follows the extraction ledger. Review is `Current`
while scientific human-decision items remain, becomes `Complete` when the queue
is clear, and remains `Not started` until extraction is available. Commit
`0e249d195af073bde347f33fa2ad7ba60720ad9b` was deployed; the production page
asserted `Extract · Complete` and `Review · Current` for the present 37-item
scientific-review workload.

The combined workspace now exposes three adjacent tabs: `Extract`, `Review`,
and `Fidelity`. Headline-to-full-text fidelity has its own tab and phase-status
indicator, while Review retains the human-decision workspace and import
control. The embedded Review workspace uses a responsive height of 160 viewport
percent, bounded between 1,000 and 1,600 pixels, so a complete Claim can usually
be reviewed without repeated scrolling inside the frame. Commit
`c833e30432469c95f2e9810b890c09e747b4d80f` was deployed. The production Extract
page returned HTTP 200 and passed assertions for all three tab panels, all three
status indicators, the enlarged Review frame, 1,415 active Claims, collapsed
study rows, and read-only version provenance.

### Review-workspace queue synchronization

The Extract summary correctly calculated the current scientific-review queue
as 7 Claims across 4 studies. The embedded Review workspace still contained a
static artifact generated on October 25, when the queue contained 37 Claims
across 18 studies. Subsequent Claim curation changed the actionable queue while
the derived review HTML remained unchanged.

Review workspaces now carry a deterministic source fingerprint covering the
current human-review Claim set, imported decisions, relevant study records,
full-text source metadata, and the committed review template. Opening an
existing workspace compares this fingerprint with its saved metadata and
atomically rebuilds the derived HTML when the queue has changed. Commit
`9e592422a3bf5030674e8a106851e45fb49c2149` was deployed. Production verification
confirmed that both Extract and Review now report 7 Claims across the same 4
studies. The route continued to return HTTP 200, and the targeted regression
suite passed 15 tests.

### Human Review Candidate Layer correction

A subsequent scientific audit established that the synchronized 7-Claim queue
was technically consistent with the curated active layer and did not represent
the remaining human-review workload. Claim curation had removed verification
mismatches and uncertain-relevance Claims before adjudication. The seven active
items were collision artifacts created when collision detection evaluated one
retained member without its complete raw collision group.

Human Review now uses an explicit Candidate Layer sourced from the immutable
raw Claim inventory. Collision resolution uses the complete raw collision group.
Formal synthesis, normalization remediation, and normalization governance
continue to use the curated active layer. Overview, Extract, Review, and
Normalize obtain their Human Review count from the shared Candidate Layer.

Review decisions now bind first to the estimate-scoped review key, with legacy
content-key compatibility. Importing decisions rebuilds the curated active
layer from raw Claims plus the review overlay. Human approvals and field or
relevance corrections can therefore enter the active layer while the raw source
records remain unchanged.

Commit `703a410d482317eef0bb565b78aed643d1871b4e` was pushed to
`extract-review-unified-workspace-20261027` and deployed as the immutable release
`/srv/living-evidence/releases/703a410d482317eef0bb565b78aed643d1871b4e`.
The complete regression suite returned 1,126 passed and one expected skip. The
sole Windows failure was the previously documented test that requires symbolic-
link creation privileges.

Production acceptance against `glp1-cancer-imported` recorded 1,699 raw Claims,
1,415 active Claims, 38 pending scientific Human Review Claims across 19 studies,
and zero active collision ghosts. The regenerated Review workspace contains the
same 38 Claims and 19 studies. Overview, Extract, Review, and Normalize each
report 38 pending Human Review Claims. The service remained active, and the
public HTTPS login endpoint returned HTTP 200.

The final counter boundary assigns Human Review to the raw Candidate Layer and
assigns pipeline remediation, normalization governance, and resolved audit
states to the curated active layer. This preserves the 38 pending scientific
decisions while keeping active pipeline remediation at zero.

The counter-boundary correction was finalized in commit
`02e332d24b3703d8b252520395936bb22382e232` and deployed as release
`/srv/living-evidence/releases/02e332d24b3703d8b252520395936bb22382e232`.
Final production acceptance confirmed Human Review = 38 across Overview,
Extract, Review, and Normalize; active pipeline remediation = 0 in Review and
Normalize; active collision ghosts = 0; service state = active; and public
login HTTP = 200.

### Normalization summary language and filter controls

The Normalization summary mixed Claim, field-value, and mapping-event units in
seven visually equivalent cards. Stored Claims and Claims with codes repeated
the same current value, Human Review duplicated the Extract and Review
workspace, and the labels `Pipeline remediation` and `Normalization governance`
required implementation knowledge to interpret.

The summary now reports active code coverage as a ratio, such as `1,415 / 1,415
Active claims with at least one normalized code`. Field-value coverage remains a
separate linked card. New provisional mappings and the Claims affected by
pending vocabulary decisions share one linked governance card, preserving their
different units and visible relationship. The engineering queue is labeled
`Active claims needing technical repair`. Human Review is presented in the
Extract and Review workspace and has been removed from the Normalization
summary.

Every summary card links to the corresponding Claim scope. A new `has_code`
filter matches the code-coverage numerator, while `Fully coded` retains the
stricter four-PICO-field definition. Normalization now offers both Search and
Apply filters submit controls for the same combined query. Find and Screen uses
an explicit Apply control for showing or hiding screening-review reasons.

The shared `Data versions in use` component is now static provenance on every
stage page. It shows the active version, import or replay lineage, and the count
of recorded versions. Version selection remains centralized in the checkpoint
workspace.

Commit `6d00f1cc53fe9da5b6d4728c723ee0634d7dc845` was pushed to
`extract-review-unified-workspace-20261027` and deployed as the immutable release
`/srv/living-evidence/releases/6d00f1cc53fe9da5b6d4728c723ee0634d7dc845`.
The pre-deployment code backup is
`/srv/living-evidence/backups/living-evidence-code-pre-6d00f1c-20261027.tar.gz`.

Production acceptance used the live `glp1-cancer-imported` store and recorded
1,415 active Claims, 1,415 Claims with at least one normalized code, 5,624 coded
field values, 424 new provisional mapping events, 1,018 Claims awaiting
vocabulary review, and zero active Claims needing technical repair. The deployed
templates contain the combined governance card, code-coverage ratio, explicit
Apply controls, and static version panel. The service remained active and
`/healthz` returned `{"status":"ok"}`. Three focused regression tests passed;
the production environment does not include the optional `httpx` dependency
needed by Starlette's in-process `TestClient`, so production acceptance used the
live store audit, deployed-template assertions, and the running health endpoint.

### Live screening-review tag toggle

The Find and Screen page initially paired the `Show review reasons` checkbox
with an Apply button. The yellow tag style declared `display: inline-block`,
which kept the tag visible even while the element carried the HTML `hidden`
attribute. The control therefore appeared to have no effect.

The checkbox now updates all screening-review tags immediately through its
`change` event. A specific hidden-state CSS rule takes precedence over the tag
display style, so review reasons are hidden on initial page load, appear as soon
as the checkbox is selected, and disappear as soon as it is cleared. The Apply
button has been removed, and the checkbox exposes switch semantics for assistive
technology.

Commit `480a01d6a039876aecf85a339a00f32173f2a0ef` was pushed to
`extract-review-unified-workspace-20261027` and deployed as release
`/srv/living-evidence/releases/480a01d6a039876aecf85a339a00f32173f2a0ef`.
The pre-deployment template backup is
`/srv/living-evidence/backups/living-evidence-code-pre-480a01d-20261027.tar.gz`.
Production verification confirmed the live `change` listener, removal of the
Apply control, active service state, and the new release path.

### Search-query metadata restoration and Evidence Dashboard consolidation

The imported GLP-1 cancer store displayed `paired-regression-fixed-109` in the
Find and Screen search field. That value identifies the fixed 109-study paired
regression input cohort. The executable PubMed query remained in the frozen
input artifact `executed-query-reference-only.txt` and had not been carried into
the imported live store.

Historical Find inputs now resolve the preserved executable query for regular
imported projects and checkpoint-replay projects. The production
`glp1-cancer-imported` store now contains the frozen query artifact. The Find
page presents the PubMed/MeSH expression beginning with
`("Glucagon-Like Peptide-1 Receptor Agonists"[Mesh] ...)`, while
`paired-regression-fixed-109` remains available as the input cohort ID. A future
checkpoint created from this store will include the restored query metadata.

Workflow step 7, its Overview entry, stage title, generated portable page, and
next-stage links are now consistently labeled `Evidence Dashboard`. Fidelity
remains available in the integrated Extract, Review, and Fidelity workspace.
The Dashboard no longer repeats Fidelity as an upstream version row, overview
metric, comparison annotation, dedicated tab, subtitle count, or view-structure
item. Existing Fidelity source data remains preserved in the store for audit.

Commit `44a3a173220892bb1c5d0adf40655bd403516cf3` was pushed to
`extract-review-unified-workspace-20261027` and deployed as release
`/srv/living-evidence/releases/44a3a173220892bb1c5d0adf40655bd403516cf3`.
The pre-deployment code backup is
`/srv/living-evidence/backups/living-evidence-code-pre-44a3a17-20261027.tar.gz`.
The Evidence Dashboard was regenerated from the live store after deployment.

Ten focused regression tests passed. Three additional demo tests passed before
the known Windows TestClient shutdown stall affected the remaining route test.
Production acceptance confirmed the full query prefix, the separate cohort ID,
the Evidence Dashboard navigation label, zero duplicate Fidelity UI markers,
active service state, and a successful `/healthz` response.

### Screening workflow semantics and conditional-completion notes

The historical Study model stores low-confidence decisions, unjudged records,
resolved reviewer disagreements, preprint status, and downstream metadata or
extraction observations in one `review_reasons` list. The Find and Screen page
previously rendered every item as a yellow pending-review tag, which made
completed tiebreaker adjudications and informational provenance appear to be
unfinished user work.

The web presentation now derives two operational views while preserving the
original audit list:

- **Pending screening review** contains low-confidence decisions and unjudged
  or unreachable adjudication states. These remain yellow and count as work.
- **Completed/conditional notes** contain tiebreaker-resolved disagreements,
  accepted preprints, and downstream metadata or extraction provenance. These
  use green tags and do not count as pending screening work.

Each view has its own live checkbox so reviewers can inspect pending decisions
and design/audit notes independently. Unrecognized legacy screening reasons
remain pending until their workflow meaning is explicitly mapped. Stage labels
on steps 1 through 7 now share the larger gray presentation used by the Extract
and Vocabulary workspaces.

Commit `7e0d444712ac9452ab21639f5199b1f301f8df6e` was pushed to
`extract-review-unified-workspace-20261027` and deployed as release
`/srv/living-evidence/releases/7e0d444712ac9452ab21639f5199b1f301f8df6e`.
The pre-deployment installed-package backup is
`/srv/living-evidence/backups/living_evidence-before-7e0d444`.

Production acceptance against the live `glp1-cancer-imported` store found 109
accepted Studies, 32 Studies with pending screening review, and 59 Studies with
completed/conditional notes. All 32 pending Studies were low-confidence
decisions; no unjudged Study remained. Completed/conditional notes covered 41
tiebreaker-resolved Studies, 23 Studies with downstream metadata or extraction
provenance, and one accepted preprint; categories can overlap within a Study.
Two focused classification tests passed, all seven stage templates compiled,
the service remained active, and `/healthz` returned `{"status":"ok"}`.

### Replay Demo parity audit

The current imported-checkpoint workflow was used as the acceptance reference
for a complete Replay Demo audit. The Replay begins with the Protocol only,
contains no Studies, Claims, or Dashboard, and records zero external requests
and zero model calls. Attempting to load Extract before Find returns the
expected `load find before extract` sequence guard.

The frozen Replay source is the immutable `fidelity/v3` snapshot of
`glp1-cancer-imported`. Sequential loading through Find, Extract, Normalize,
Canonical Questions, evidence comparison, Fidelity, and Dashboard reproduced
109 accepted Studies, 1,699 raw Claims, 1,415 active curated Claims, 1,262
Canonical Questions, the Normalization Completion Gate, and the generated
Dashboard. Final Study, raw Claim, active Claim, Canonical Question, mismatch,
Fidelity, Dashboard, and Completion Gate artifacts matched the source snapshot
exactly.

The audit found one frozen-input metadata gap. The fidelity snapshot retained
`paired-regression-fixed-109` as its cohort ID, while the executable PubMed/MeSH
query remained at the parent project root. Replay query recovery now checks the
immutable snapshot and its owning project root. New Replay manifests store the
full executable query plus the separate cohort ID, and existing Replay projects
recover the same display value when their earlier manifest contains the cohort
placeholder.

The curated-Claim path is now covered by Replay regression assertions: Extract
loads the 1,415 active Claims with downstream normalization codes hidden, and
Normalize restores the untouched frozen coded Claims. This protects the current
active-layer counts from returning to the older raw-only presentation.

Commit `18d13458a940984e515f332f71a2187801069c08` was pushed to
`extract-review-unified-workspace-20261027` and deployed as release
`/srv/living-evidence/releases/18d1345aa`. The installed-package backup is
`/srv/living-evidence/backups/living_evidence-before-18d1345`. The superseded
pre-curation timestamp Replay was moved intact to
`/srv/living-evidence/audit-archives/`, and the current
`Living Evidence Real Replay Demo` was rebuilt in the Protocol-only initial
state. Its recorded query now begins with the frozen GLP-1 PubMed/MeSH
expression, its completed-stage list is empty, and the service health endpoint
returns `{"status":"ok"}`.

## 2026-11-02 — Queued data-layer investigations after the interface milestone

Two data-layer follow-up objectives are recorded for the next development
cycle:

1. **Complete the 109-study corpus as far as licensing and source availability
   permit.** Audit every accepted Study's full-text identity and access
   disposition, pursue the unresolved sources through the approved recovery
   routes, preserve explicit unavailable dispositions, and run the downstream
   extraction and verification work for every newly recovered document. Report
   the 109-study funnel before and after recovery.
2. **Investigate the small formal comparison set.** The current active layer
   contains 1,415 Claims and 1,262 Canonical Questions. Only five Canonical
   Questions currently pass the formal-synthesis gate; 1,257 carry
   `canonical:provisional_code`, including 36 that also lack a comparator code.
   The five eligible Questions form five singleton question clusters because
   all ten pairwise comparisons have outcome-axis distance `1.0`. Three of the
   five Questions contain quantitative comparison rows; two contain narrative
   Claims only. The investigation will review vocabulary governance, missing
   comparator coding, eligibility semantics, narrative-result presentation,
   and recomputation of Canonicalization and Mismatch after the relevant data
   decisions are published.

These objectives remain separate from the current interface release and must be
validated through a new data checkpoint before they are incorporated into a
future portable bundle.

## 2026-11-02 — Interface-created full-store checkpoints

The checkpoint workspace now provides a `Create full checkpoint` action. It
freezes the complete current store without rerunning a pipeline stage or
calling an external service. The system derives the checkpoint label from the
furthest completed materialized workflow contract, while the snapshot includes
all current store content, including the generated Dashboard when present.

Before the snapshot is created, artifact-backed phase metadata is reconciled
and recorded in lineage. The new checkpoint receives a collision-safe version,
an operator-supplied purpose, a `full-store-freeze` kind, and a
`dashboard_included` flag. The Checkpoints page previews the selected contract
and current Study, active-Claim, Canonical Question, and Dashboard coverage.
After creation, the new immutable version appears in the existing inspection
and export workflow.

Acceptance covered whole-store copying, exclusion of nested checkpoint
catalogs, collision-safe versioning, active-version registration, purpose and
lineage metadata, Python compilation, and Jinja template compilation. Eleven
checkpoint-focused tests passed. The Windows Starlette `TestClient` remains
affected by the previously documented shutdown deadlock, so the production
route is additionally verified through the deployed HTTP service.
