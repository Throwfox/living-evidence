# Checkpoint Import and UI Integration Runbook

Date: 2026-10-18
Status: In progress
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

The central import service will:

1. Select a historical store checkpoint and version.
2. Validate required files, stage completeness, schema compatibility, and
   protocol compatibility.
3. Copy the validated snapshot into a new target store.
4. Rebase store paths and reconcile checkpoint and active-version metadata.
5. Record source store, source phase and version, import time, validation
   results, and lineage.
6. Expose the resulting store to the Web interface and allow the next
   compatible downstream stage to run.

The CLI and Web interface will call the same import service and receive the
same structured validation and import report.

## Checklist

- [x] Freeze the validated pipeline-hardening baseline.
- [x] Create branch `checkpoint-import-and-ui-integration-2026-10` from the
      hardening baseline.
- [x] Integrate frozen commit `286a107` from `shuyan-ui`.
  - [x] Review pipeline-related changes.
  - [x] Resolve merge conflicts with explicit decisions.
  - [x] Run focused UI, checkpoint, protocol-freshness, and extraction tests.
- [ ] Implement the central historical-checkpoint import service.
  - [ ] Source selection and dry-run inspection.
  - [ ] Completeness and compatibility validation.
  - [ ] Safe creation of a new target store.
  - [ ] Store-path and checkpoint-catalog reconciliation.
  - [ ] Import lineage and structured report.
  - [ ] Downstream continuation decision.
- [ ] Add the CLI import command.
- [ ] Add the Interface import workflow.
- [ ] Complete isolated validation.
  - [ ] Development store.
  - [ ] CLI import store.
  - [ ] Interface import store.
  - [ ] CLI/Interface paired comparison.
  - [ ] Downstream continuation test.
- [ ] Complete delivery.
  - [ ] Full regression suite.
  - [ ] Finalize this runbook and acceptance report.
  - [ ] Push the integration branch.
  - [ ] Open a pull request.
  - [ ] Publish the approved checkpoint validation bundle with manifest and
        checksum.

## Planned validation layout

All target stores will be generated from the same frozen historical source.

```text
checkpoint-import-validation/
|-- source-history/          # frozen source checkpoint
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
