# Checkpoint Bundle Export and Import User Guide

This guide explains how to transfer a Living Evidence project checkpoint through
the command-line interface (CLI) or the Web Interface. Both entry points use the
same validation, export, inspection, and import services.

## 1. What the feature does

An export packages one selected pipeline checkpoint as a portable
`.lecp.zip` bundle. The selected checkpoint represents the cumulative project
state available at that stage, including the upstream data required to continue
the workflow.

Each new bundle contains:

- `manifest.json`, which records source identity, stage, file inventory,
  checksums, compatibility metadata, and the recommended continuation stage;
- `<bundle-name>-instruction.md`, an English handoff summary generated during
  export and validated through the manifest; and
- `payload/`, which contains the checkpoint's project data.

An import validates the complete bundle and creates a new project store. The
new store receives a local checkpoint at version 1, an import-lineage event,
and an audit report under `_audit/imports/`. The source checkpoint phase and
version remain recorded in provenance.

## 2. Setup

Run the following commands from the repository root:

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[dev,ui]"
```

The installed commands are:

```text
living-evidence
living-evidence-ui
```

The default data locations are relative to the current working directory:

```text
stores/                 live project stores
checkpoint-bundles/     portable checkpoint bundles
config.json             application configuration
```

Use the same bundle directory for CLI and Web Interface work. A custom directory
can be supplied with `--root`, `--output`, or `--bundles-root`, depending on the
command.

## 3. CLI workflow

### Step 1: list the source project's checkpoints

```powershell
living-evidence checkpoints --store "stores/glp1-cancer" --format text
```

Choose the phase and version that represent the desired handoff point. A later
checkpoint normally contains more completed stages. The checkpoint inspection
will calculate the exact continuation stage.

### Step 2: export the selected checkpoint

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
An explicit filename ending in `.lecp.zip` creates the requested artifact name:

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

### Step 3: list available bundles

```powershell
living-evidence checkpoint-bundles `
  --root "checkpoint-bundles" `
  --format text
```

### Step 4: inspect the bundle and proposed destination

```powershell
living-evidence checkpoint-bundle-inspect `
  "checkpoint-bundles/glp1-cancer-normalization-haoran-20261018-bundle.lecp.zip" `
  --target-store "stores/glp1-cancer-imported" `
  --format text
```

Proceed when the report shows `Compatible: True`. Review the following fields:

- source checkpoint phase and version;
- payload file and byte counts;
- recommended next stage;
- Completion Gate status and reasons;
- validation warnings or errors; and
- bundle SHA-256.

Bundle compatibility confirms that the artifact can be safely materialized in
the proposed store. The Completion Gate reports the scientific readiness of the
recorded pipeline stage. A compatible bundle may retain a blocked Completion
Gate and resume at the stage named in `Next stage`.

### Step 5: run an import dry run

```powershell
living-evidence checkpoint-bundle-import `
  "checkpoint-bundles/glp1-cancer-normalization-haoran-20261018-bundle.lecp.zip" `
  --target-store "stores/glp1-cancer-imported" `
  --project-name "GLP-1 Cancer Imported Checkpoint" `
  --dry-run `
  --format text
```

The dry run validates the source bundle and proposed destination and leaves the
project library unchanged.

### Step 6: import the bundle

```powershell
living-evidence checkpoint-bundle-import `
  "checkpoint-bundles/glp1-cancer-normalization-haoran-20261018-bundle.lecp.zip" `
  --target-store "stores/glp1-cancer-imported" `
  --project-name "GLP-1 Cancer Imported Checkpoint" `
  --format text
```

Successful output reports the new store, imported source checkpoint, recommended
next stage, Completion Gate, and audit-report path.

### Step 7: verify and continue

```powershell
living-evidence status `
  --store "stores/glp1-cancer-imported" `
  --format text
```

Confirm the project name, study and claim counts, active local checkpoint,
Completion Gate, and recommended action. Continue from the stage reported by
the inspection and status commands.

The same commands work on macOS and Linux with ordinary line continuation or
single-line syntax. The module form is also available:

```text
python -m living_evidence.tools.schema.cli <command> <arguments>
```

## 4. Web Interface workflow

### Start the Interface

```powershell
living-evidence-ui `
  --stores-root "stores" `
  --bundles-root "checkpoint-bundles" `
  --config "config.json" `
  --host 127.0.0.1 `
  --port 8000
```

Open `http://127.0.0.1:8000` in a browser.

### Export through the Interface

1. Open the source project from the project library.
2. Select **Checkpoints** in the project navigation.
3. Select **Export bundle**.
4. Choose the checkpoint phase and version.
5. Enter the responsible person or team in **Owner or team**.
6. Select **Preview export**.
7. Review the checkpoint identity, file count, payload size, phase state,
   continuation stage, owner, content SHA-256, Completion Gate, and validation
   findings.
8. Select **Create bundle** when the preview shows **ready**.
9. Record the displayed bundle path and archive SHA-256.

The bundle is created in the directory configured by `--bundles-root`. The
success panel also reports the embedded English instruction filename.

### Import through the Interface

1. Place the `.lecp.zip` file directly in the configured bundle directory.
2. Open the project-library home page.
3. Locate the **Import checkpoint** card and select **Open bundle import**.
4. Choose the bundle from the list.
5. Enter a unique **New project name**.
6. Select **Inspect bundle**.
7. Review source project, checkpoint, payload size, phase state, continuation
   stage, new project address, bundle SHA-256, Completion Gate, checkpoint
   counts, and validation findings.
8. Select **Import as new project** when the preview shows **ready**.
9. Review the imported project overview and continue from the displayed stage.

The Interface verifies the archive SHA-256 again at confirmation time. A changed
bundle returns to inspection so the user can review the current artifact.

## 5. Expected files after transfer

The exchange directory contains the portable artifact:

```text
checkpoint-bundles/
`-- <bundle-name>.lecp.zip
```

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

The local checkpoint version starts at 1 so future runs in the imported project
can create their own version sequence. The lineage and audit report retain the
original source phase, source version, bundle SHA-256, payload SHA-256, protocol
SHA-256, source checkpoint catalog, and recommended next stage.

## 6. Common issues

| Message or condition | Action |
|---|---|
| No bundles appear in the Interface | Copy the `.lecp.zip` file into the directory supplied through `--bundles-root`, then reload the page. |
| The destination project already exists | Choose a unique project name or target-store path. |
| Preview reports `blocked` | Read every validation finding and resolve errors before export or import. |
| The bundle changed after preview | Inspect the bundle again and confirm its current SHA-256. |
| Checksum, size, path, manifest, or UTF-8 validation fails | Obtain a clean copy from the sender and verify the archive SHA-256 through the delivery channel. |
| The source checkpoint is unavailable | Run or restore the required stage so the source project has a recorded checkpoint. |
| Export reports that the output already exists | Choose a new `.lecp.zip` filename or remove the obsolete artifact through the project's approved file-management process. |
| Completion Gate is blocked after import | Follow the displayed gate reasons and resume at the recorded next stage. |

## 7. Handoff checklist

Provide the recipient with:

- the `.lecp.zip` bundle;
- the archive SHA-256 through the delivery message;
- this user guide;
- the code branch or release used for import; and
- the approved storage location for bundles containing article full text.

The recipient should:

1. place the bundle in the configured exchange directory;
2. compare the archive SHA-256 with the delivery message;
3. inspect the bundle against a new destination;
4. complete a CLI dry run or Interface preview;
5. import it as a new project;
6. compare the study, claim, and checkpoint counts with the instruction summary;
7. review the Completion Gate and recommended next stage; and
8. continue the pipeline from that stage.

## 8. Access and integrity

Bundles may contain article full text. Store and transmit them through locations
approved for the source licenses and project access policy. API keys,
configuration files, credentials, and private keys are excluded during export.

Treat the bundle as an immutable artifact. Use a new bundle filename for a new
export and verify the archive SHA-256 after every transfer.
