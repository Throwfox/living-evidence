# Checkpoint Bundle Import and Export User Guide

This guide explains how to use a Living Evidence checkpoint bundle through the
Web Interface or the command-line interface (CLI). Both entry points use the
same validation, import, and export services.

> **Shuyan UI updates · 2026-10-21–22** — Sections 2.4–2.10 describe the updated
> Review and synthesis steps A–C, including terminology management, question browsing, evidence comparison, checkpoint history, Check fidelity, and Explore evidence. For a detailed walkthrough, implementation
> change log, and Haoran (local 8021) / Shuyan (local 8019) comparison, see
> [Shuyan UI updates and user guide](shuyan-ui-updates-and-user-guide-20261021.md).
> Local port numbers are session configuration, not product versions. Compare
> the same bundle/checkpoint and keep the two project stores separate.

## 1. One-time application setup

Complete this section once after cloning the Living Evidence project code. This
setup installs the project as a Python package and adds the dependencies required
by the CLI and Web Interface. Users who can already run both commands shown under
**Verify the installation** can proceed directly to Section 2.

### Requirements

- Python 3.11 or newer;
- a local checkout of the Living Evidence repository; and
- the `checkpoint-import-and-ui-integration-2026-10` branch, or a later branch
  or release that includes the checkpoint-transfer feature.

### Create and install the application

Open PowerShell in the repository root and run:

```powershell
git checkout checkpoint-import-and-ui-integration-2026-10
python --version
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[ui]"
.venv\Scripts\Activate.ps1
```

These commands create an isolated Python environment in `.venv/`, install the
current Living Evidence source code in editable mode, and install the Web
Interface dependencies, including FastAPI, Uvicorn, Jinja2, and form-processing
support.

The installation provides two user commands:

```text
living-evidence       command-line pipeline and checkpoint operations
living-evidence-ui    Web Interface
```

### Verify the installation

```powershell
living-evidence --help
living-evidence-ui --help
```

Both commands should display their available options.

### Start a later session

The application remains installed inside `.venv/`. For each new PowerShell
session, open the repository root and activate the environment:

```powershell
.venv\Scripts\Activate.ps1
```

Then proceed to Section 2 to import a bundle or Section 3 to export a checkpoint.

The default working locations are relative to the repository root:

```text
stores/                 live project stores
checkpoint-bundles/     portable checkpoint bundles
config.json             application configuration
```

The Web Interface and CLI should use the same `checkpoint-bundles/` exchange
directory. Custom locations can be supplied through the command options shown
below.

## 2. Import a checkpoint bundle

Import is the usual starting point for a user who receives an existing project
checkpoint. It validates the bundle and creates a new project in `stores/`.

### 2.1 Import through the Web Interface

#### Start the Interface

```powershell
living-evidence-ui `
  --stores-root "stores" `
  --bundles-root "checkpoint-bundles" `
  --config "config.json" `
  --host 127.0.0.1 `
  --port 8000
```

Open `http://127.0.0.1:8000` in a browser.

#### Import the bundle

1. Place the `.lecp.zip` file directly in `checkpoint-bundles/`, or in the
   directory supplied through `--bundles-root`.
2. Open the project-library home page.
3. Locate the **Import checkpoint** card and select **Open bundle import**.
4. Choose the bundle from the list.
5. Enter a unique **New project name**.
6. Select **Inspect bundle**.
7. Review the source project, checkpoint, payload size, recorded phase state,
   continuation stage, new project address, bundle SHA-256, Completion Gate,
   checkpoint counts, and validation findings.
8. Confirm that the preview shows **ready**.
9. Select **Import as new project**.
10. Review the imported project overview and continue from the displayed stage.

The Interface verifies the archive SHA-256 again when the import is confirmed.
It requests a new inspection when the artifact has changed since preview.

### 2.2 Import through the CLI

The examples below use this bundle:

```text
checkpoint-bundles/glp1-cancer-normalization-haoran-20261018-bundle.lecp.zip
```

#### List available bundles

```powershell
living-evidence checkpoint-bundles `
  --root "checkpoint-bundles" `
  --format text
```

#### Inspect the bundle and proposed destination

```powershell
living-evidence checkpoint-bundle-inspect `
  "checkpoint-bundles/glp1-cancer-normalization-haoran-20261018-bundle.lecp.zip" `
  --target-store "stores/glp1-cancer-imported" `
  --format text
```

Proceed when the report shows `Compatible: True`. Review the source checkpoint,
payload counts, recommended next stage, Completion Gate, validation findings,
and bundle SHA-256.

#### Run a dry run

```powershell
living-evidence checkpoint-bundle-import `
  "checkpoint-bundles/glp1-cancer-normalization-haoran-20261018-bundle.lecp.zip" `
  --target-store "stores/glp1-cancer-imported" `
  --project-name "GLP-1 Cancer Imported Checkpoint" `
  --dry-run `
  --format text
```

The dry run validates the source bundle and proposed destination while keeping
the project library unchanged.

#### Import the bundle

```powershell
living-evidence checkpoint-bundle-import `
  "checkpoint-bundles/glp1-cancer-normalization-haoran-20261018-bundle.lecp.zip" `
  --target-store "stores/glp1-cancer-imported" `
  --project-name "GLP-1 Cancer Imported Checkpoint" `
  --format text
```

Successful output reports the new store, imported source checkpoint,
recommended next stage, Completion Gate, and audit-report path.

#### Verify the imported project

```powershell
living-evidence status `
  --store "stores/glp1-cancer-imported" `
  --format text
```

Confirm the project name, study and claim counts, active local checkpoint,
Completion Gate, and recommended action. Continue from the stage reported by
the inspection and status commands.

### 2.3 What the import creates

The imported project appears as a new store:

```text
stores/<new-project-slug>/
|-- state.json
|-- studies/
|-- claims/
|-- fulltext/
|-- _audit/imports/<import-id>.json
`-- _checkpoints/<source-phase>/v1/
```

The imported project starts its local checkpoint sequence at version 1. The
lineage and audit report retain the original source phase, source version,
bundle SHA-256, payload SHA-256, protocol SHA-256, source checkpoint catalog,
and recommended next stage.

### 2.4 Review claims and manage terminology

> **Updated by Shuyan:** unlike the Haoran comparison UI, this workspace defaults
> to flagged claims, renders Markdown source evidence, separates field mapping
> decisions from shared-term edits, and supports direct project saves. Export/import
> remains available for offline handoff.

Open **Review claims** and generate the review artifact. The default **Needs
review** view retains system-flagged claims; **All claims** retains all extracted
claims. **Awaiting verdict**, **Flagged for follow-up**, and **Verdict recorded**
separate human progress from the original system flags. Saved judgments are
loaded together with browser drafts; the system flag count itself is unchanged
by selecting a verdict. A study selector lists only studies matching the view.

Compare the extracted fields with the Markdown-formatted source panel and select
`approve`, `reject`, or `flag`. Relevance and finding corrections are optional
separate decisions. **Save reviews to project** persists the current judgments
and creates a review-import checkpoint. Wait for **Saved to project**; a conflict
or failure means the page has not confirmed success. Browser edits remain drafts
until saved. **Export reviews** and the existing **Import reviews** workflow remain
available for backup and offline handoff. Export drafts before reloading a stale
page if you need to preserve them.

Each PICO field has **Check terminology**. Its dialog shows the original
expression/quote, current standard term, definition when available, and code.
Confirm the mapping, choose another existing concept in the same dimension, or
leave it uncertain with a note, then **Save field decision to project**. This is a
separate save from claim verdicts. A mapping confirmation never validates a shared
concept definition. Missing definitions are explicitly unknown. The dialog is
available even when a field is uncoded; an uncoded field cannot be confirmed.

Use **Normalize → Advanced terminology management → Manage project terminology
library** for shared concept maintenance. It covers the four core PICO dimensions plus data-source and confounder codes. Search names, codes, and original expressions;
expand a concept to inspect associated study/claim/field uses and recorded quotes.
The first 60 matching concepts are shown; narrow the search for additional entries.
The library includes installed entries and otherwise unknown codes referenced by
claims. It does not reconstruct missing source vocabulary definitions.

Advanced actions are project-local: change a display name without changing the
meaning, confirm a supplied concept definition, or merge equivalent codes in the
same dimension. Enter a reason and preview affected uses before confirmation.
A merge updates current references in its dimension, retains the old-code redirect and audit
history, and adds the old label/synonyms to the retained entry. Original extracted
expressions and quotes stay unchanged. Other projects' installed vocabulary is
not edited. The saved project library is used by subsequent Normalize runs.

Two downloads are available: **Export change history** (before/after values,
reason, time, affected uses) and **Export complete library and mappings**
(entries including redirects, current PICO, data-source and confounder uses, saved mapping decisions,
project identifier and revision). Exports describe saved project data, not browser
drafts, and include unknown-definition entries explicitly. These JSON exports are
records; automatic reimport of library exports is not implemented.

Terminology decisions do not automatically clear proposal adjudications or
recompute the completion report. Mapping changes invalidate its claims fingerprint;
use the existing Normalize/proposal-review workflow to update scientific readiness.
A subsequent Normalize run reuses confirmed/reassigned mappings when claim content identity and the original expression still match and the target exists in the project vocabulary. Uncertain human mappings remain semantic tasks. Changed claim identities or unavailable target concepts require renewed checking. Snapshot restore can roll back
project-local terminology records along with other project data. Open editors
reject writes if their project revision has changed; reload current data first.

Review artifacts served by the web app are regenerated with current data so saved
judgments and term metadata reload. Standalone downloaded HTML remains an offline
snapshot; direct saves require the running application at the same origin. After
code changes, install updated dependencies, restart the service, and refresh.

### 2.5 Continue at synthesis step A: Unify research terminology

> **Updated by Shuyan:** imported results are visible without rerunning Normalize.
> The advanced terminology-management card is followed by a separate, collapsed
> rerun card. Existing completion failures remain directly visible.

For a project without results, the page offers **Start terminology matching** and explains the expected output. A project with saved results opens directly in the results/task view; no rerun is required to see imported results. Rerunning is collapsed under **Need to update results?**, and BioPortal is under **Advanced settings for the next run**. These settings affect only the next execution. Status labels use plain language rather than internal enum names.

The Normalize page now leads with the active data version, saved terminology
results, and tasks blocking the next step. **Confirm concepts** counts claims
requiring semantic review; **Resolve missing required codes** counts claims with
missing core codes; **Incomplete processing** counts unfinished fields, including
service failures. These categories can overlap and are distinct from the broader
Review queue. The saved report's time and readiness counts are shown explicitly.

Expand **Claims blocking the next step** to see affected fields. Generate or
refresh the Review artifact after restoring a version, then use **View claim and
source** to open the affected claim with its evidence. Vocabulary decisions and
claim verdicts remain separate, with the export/import boundaries described above.

**Check completion conditions again** is read-only: it validates the saved report
and checks its claims fingerprint without model calls or writes. If claims have
changed, rerun Normalize to recompute the report. It does not apply vocabulary
edits or resolve pending decisions automatically. Only a passing current gate
shows the continuation link to organize questions.

**Run terminology matching** is a separate operation that updates claims and
creates a checkpoint, requires configured services, and may incur API usage.
Optional BioPortal grounding remains available. **Change data version** contains
the restore controls; restoring changes the working data and review counts.

### 2.6 Continue at synthesis step B: Organize evidence by research question

> **Updated by Shuyan:** the Canonicalize page now presents saved questions and evidence, with raw JSON under technical details.

Check the active versions and any incomplete-normalization warning. Read included/excluded claim totals and the research-question count. Search questions by name, code, ID, or study title; filter coding status; click a question for its PICO components and associated evidence. Results are paginated, 20 per page. A validated coding status is not human approval.

Inspect recorded exclusion reasons. New runs retain exact excluded claim IDs; older results may only have counts, explicitly marked as such. Excluded claims remain in the project. A saved fingerprint warns when grouping inputs changed.

With no questions, use **Organize research questions**. To update existing groups, expand **Update research-question groups**. Rebuilding changes project data and creates a checkpoint. Advanced settings control broader-outcome rollup and claim roles. **Allow incomplete normalization (audited override)** requires a reason, retains a warning, and permits exploratory continuation without resolving the Normalize gate or other exclusions.

### 2.7 Continue at synthesis step C: Compare evidence across studies

> **Updated by Shuyan:** the Mismatch page now displays evidence groups and expandable study findings rather than only a JSON count summary.

The top summary is ordered **Research questions → Evidence groups → Groups with opposing effects**. Click the opposing-effect count to focus on those groups; all groups remain available with opposing effects first. Search or filter and expand a group to inspect its questions, studies, estimates, confidence intervals, and numeric directions. Follow **View source evidence** to return to Review.

Opposing effects flags both increase and decrease; it does not determine which study is correct. Same direction does not establish evidence quality. Single findings, mixed results, and insufficient information are shown separately. Narrative claims are not included in numeric direction comparisons. Similarity groups can connect indirectly and do not establish suitability for meta-analysis.

Opening, searching, and paging read saved results without rerunning calculations. **Calculation details** contains pair counts; **Update comparison** contains clustering and PICOS-filter controls. PICOS filtering selects questions and does not perform clustering. Running an action saves a project version. After upstream grouping changes, rerun comparison to refresh its saved results. Incomplete-normalization results remain exploratory. Continue to Check fidelity to inspect saved assessments when ready.

For examples, detailed action boundaries, and limitations, see the [Shuyan UI updates and user guide](shuyan-ui-updates-and-user-guide-20261021.md).

### 2.8 Inspect checkpoint history before restoring or exporting

**Shuyan update · 2026-10-22:** Checkpoints are displayed as responsive cards with stage/version, recorded timestamp, and concise result summaries. Summary values come only from the selected checkpoint's saved counts, not current project totals. A missing value is **Not recorded**, not zero.

Expand **View checkpoint details** to inspect all saved results and settings; complete JSON remains under **Technical details**. Recorded incomplete-normalization warnings remain visible. Expand **Restore this checkpoint…**, verify its identity and timestamp, and then use the named restore button. Restoration changes working data and first saves a safety checkpoint. Opening details does not restore or rerun anything. **Export bundle** opens the existing checkpoint-selection workflow.

### 2.9 Check fidelity using saved assessments

**Shuyan update · 2026-10-22:** Fidelity results remain visible after reopening or refreshing the page. The browser reads the current working version's `fidelity/map.json`; missing details and ledger-only summaries are explicitly identified.

Check the active Fidelity version, then read **Not assessed → Studies assessed → Studies with flagged statements** from left to right. These counts are derived from saved study verdicts. The stage last-run time is a ledger timestamp, not proof of successful assessment. Zero assessed studies means no fidelity conclusions are available, even if the stage completed or the configured judge mode was on. Search/filter studies and expand each paper for the statement, recorded assessment, rationale, mapped claims, source provenance, and any failure note. Unassessed is never counted as supported. Mapped claim IDs link to source evidence when Review exists; otherwise generate Review first. Missing mappings and reasons remain explicit. Technical summary preserves artifact and ledger counts separately.

Existing results place rerun controls under **Update fidelity assessment**. Rerunning changes stored assessments and creates a checkpoint; browsing does not. Model configuration and extracted evidence coverage affect the assessment. Restoring a version restores its working data; upstream edits do not automatically refresh saved fidelity results. For interpretation and limitations, see the [Fidelity walkthrough and implementation audit](shuyan-ui-updates-and-user-guide-20261021.md#14-check-fidelity-saved-assessment-browser-2026-10-22).

### 2.10 View the dashboard build output

In **Explore evidence**, use **Open evidence dashboard** to view an existing saved result in a new tab, or inspect the preview. If no dashboard exists, use **Generate evidence dashboard**. This is the final workflow step, and the project remains editable. After saving upstream changes and rerunning affected analyses, use the visible **Update dashboard** button beside **Open evidence dashboard**. This replaces the generated file without rerunning upstream analyses. Availability does not establish freshness or completeness. The original backend build-result JSON is available under the collapsed **Technical details** section at the bottom of the page. Expanding it does not rebuild the dashboard or change data.

### 2.10 Explore evidence and update the generated dashboard

**Shuyan update · 2026-10-22:** **Explore evidence** is marked as the final workflow step and headed **Your evidence dashboard**. A saved dashboard provides two visible actions: **Open evidence dashboard** opens a new tab, and **Update dashboard** regenerates the HTML from current saved project files. An embedded preview and links to project overview and checkpoint history follow.

Without a saved dashboard, use **Generate evidence dashboard**. Generation does not run missing upstream analyses, so sections can remain empty. A saved dashboard is a snapshot: the page does not verify its build time, source checkpoint, or freshness. After saving upstream edits, rerun affected analyses before updating the dashboard. Updating replaces the generated HTML; it is not an upstream rerun or a scientific assessment.

After a build response, **Technical details** at the bottom preserves the backend's original build-result JSON, with wrapped and bounded output. The final-step label does not lock the project; return to earlier pages whenever updates are needed. See the [Dashboard layout and data boundaries](shuyan-ui-updates-and-user-guide-20261021.md#15-dashboard-build-details-2026-10-22).

## 3. Export a checkpoint bundle

Export packages one selected pipeline checkpoint as a portable `.lecp.zip`
bundle. The selected checkpoint contains the cumulative project state available
at that stage and the upstream data required for continuation.

Each exported bundle contains:

- `manifest.json`, which records source identity, stage, file inventory,
  checksums, compatibility metadata, and the recommended continuation stage;
- `<bundle-name>-instruction.md`, an English summary generated during export
  and validated through the manifest; and
- `payload/`, which contains the checkpoint project data.

### 3.1 Export through the Web Interface

Start the Interface with the command shown in Section 2.1, then:

1. Open the source project from the project library.
2. Select **Checkpoints** in the project navigation.
3. Select **Export bundle**.
4. Choose the checkpoint phase and version.
5. Enter the responsible person or team in **Owner or team**.
6. Select **Preview export**.
7. Review the checkpoint identity, file count, payload size, phase state,
   continuation stage, owner, content SHA-256, Completion Gate, and validation
   findings.
8. Confirm that the preview shows **ready**.
9. Select **Create bundle**.
10. Record the displayed bundle path and archive SHA-256.

The Interface writes the bundle to the directory configured by
`--bundles-root`. The success panel also reports the embedded English
instruction filename.

### 3.2 Export through the CLI

#### List the project's checkpoints

```powershell
living-evidence checkpoints `
  --store "stores/glp1-cancer" `
  --format text
```

Choose the phase and version that represent the desired continuation point.

#### Export with an automatically generated filename

```powershell
living-evidence checkpoint-export `
  --store "stores/glp1-cancer" `
  --phase normalize `
  --version 8 `
  --owner "Haoran" `
  --output "checkpoint-bundles" `
  --format text
```

When `--output` names a directory, the exporter creates a timestamped filename.

#### Export with a specified filename

```powershell
living-evidence checkpoint-export `
  --store "stores/glp1-cancer" `
  --phase normalize `
  --version 8 `
  --owner "Haoran" `
  --output "checkpoint-bundles/glp1-cancer-normalization-haoran-20261018-bundle.lecp.zip" `
  --format text
```

Successful output reports the bundle path, archive SHA-256, embedded instruction
filename, payload file and byte counts, recommended next stage, and Completion
Gate status.

The bundle appears in the exchange directory:

```text
checkpoint-bundles/
`-- <bundle-name>.lecp.zip
```

## 4. Read the validation results

The import and export previews display the same core information:

- **Compatible / ready** confirms that the selected checkpoint or bundle passes
  the structural and version checks required for the requested operation.
- **Next stage** identifies where pipeline execution should continue.
- **Completion Gate** reports whether the scientific requirements for the
  recorded stage have been satisfied and lists any remaining reasons.
- **Content SHA-256** identifies the checkpoint payload.
- **Bundle SHA-256** identifies the complete portable archive.
- **Checkpoint counts** summarize the studies, claims, fields, normalization
  results, and other stage-specific units recorded at export.

Bundle compatibility confirms that the artifact can be materialized in the
proposed store. A compatible bundle can retain an active Completion Gate and
resume at the stage named in **Next stage**.

## 5. Command form on other systems

The examples use Windows PowerShell. The same commands work on macOS and Linux
with ordinary shell line continuation or single-line syntax.

The module form is available when the console script is outside the active
environment:

```text
python -m living_evidence.tools.schema.cli <command> <arguments>
```

## 6. Access and integrity

Bundles may contain article full text. Store and transmit them through locations
approved for the source licenses and project access policy. API keys,
configuration files, credentials, and private keys are excluded during export.

Treat each bundle as an immutable artifact. Use a new filename for a new export
and verify the archive SHA-256 after every transfer.

Dashboard evidence groups use short outcome headings and expandable research-question lists. Read the labeled claim table for estimates and confidence intervals; repeated study titles can represent distinct claims. Role filters change visible rows, not the saved group membership or agreement. The cluster view retains per-row effect plots with an explicit independent-scale label. Do not compare point positions or interval lengths across rows. Regenerate an older dashboard to apply these presentation changes.


## Working-state continuity: stage versions are not independent (2026-10-28)

**Restore project to this checkpoint** rolls back the whole working project, including files created by other stages. It is not a way to combine Normalize from one time with Fidelity from another. The shared version panel warns about later results disappearing and asks for confirmation. Inactive means absent from the selected snapshot, not necessarily never run.

For a continuous result, run Organize questions, Compare evidence and Check fidelity in the same working state, then use **Update dashboard**. Fidelity does not itself delete the saved questions or comparison results, and running it does not automatically rebuild `dashboard.html`. Restore historical versions only when a whole-project rollback is intended; save/export current work first. Do not silently merge unrelated historical snapshots to populate missing dashboard sections. See the [continuity audit](shuyan-ui-updates-and-user-guide-20261021.md#17-whole-project-restore-and-dashboard-continuity-audit-2026-10-28).


## No-new-model walkthrough project (2026-10-28)

Local project: `haoran-bundle-shuyan-walkthrough-20261028` on 8019. This independent project was created with the official checkpoint importer from the original imported project's Normalize v1 snapshot, not by rerunning extraction or normalization. It starts with 109 studies and 1,663 claims. The original portable archive was not found locally during setup; this is a reimport of its previously saved imported checkpoint, not a new archive inspection.

1. Open the new project and inspect Review; save decisions only when intended.
2. In Normalize terms, read existing results. Do not run Extract evidence, terminology matching, Find, or downstream replay for this walkthrough. No model call is required to inspect imported data.
3. In Organize questions, use the audited incomplete-normalization override only for exploratory testing and record the reason `UI walkthrough using imported normalization; no new model execution`. This local grouping does not resolve the saved normalization gate.
4. Run Compare evidence using the desired local threshold. This calculation does not call a model.
5. Check fidelity may have no results. Skip its run to avoid new model calls; do not interpret missing or unjudged results as a successful assessment. Real new Fidelity assessments can use paid configured services.
6. Generate the dashboard from this working state. Questions, clusters and distances can be present while Fidelity explicitly has no assessment. Do not restore other stage snapshots to fill missing sections.

These instructions do not disable API keys or add a billing lock. Avoiding the model-backed actions above is required to keep this manual walkthrough free of new model calls. Existing projects and the original 8021 comparison remain unchanged.


### Consistent version-control placement (2026-10-28)

Find & screen, Extract evidence, Review claims, Normalize terms, Organize questions, Compare evidence, Check fidelity, and Explore evidence now share a bottom-of-page **Data versions and restore controls** card. Expand its heading to access controls. Existing phase selectors and whole-project restore confirmation are retained. Pages without phase selectors link to checkpoint history instead of inventing a stage version. The shared template is `_version_controls.html`; controls appear after results and technical details. This layout update does not restore data, execute models, or change checkpoint semantics.


Version-selector clarification: Review exposes recorded review-import and extraction checkpoints; Explore evidence exposes recorded Normalize, Organize questions, Compare evidence, and Fidelity checkpoints. A selector is shown even when only one saved version exists. Dropdown choices come from the reconciled checkpoint catalog. No Dashboard checkpoint or independent per-tab version is invented. Selecting and confirming restores the whole project; it is not a preview.
