# Checkpoint Bundle Import and Export User Guide

This guide explains how to use a Living Evidence checkpoint bundle through the
Web Interface or the command-line interface (CLI). Both entry points use the
same validation, import, and export services.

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
