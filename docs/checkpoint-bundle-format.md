# Living Evidence Checkpoint Bundle Format

Format identifier: `living-evidence-checkpoint`

Format version: `1`

File extension: `.lecp.zip`

## Related user-interface guide

For Shuyan's 2026-10-21 Review, terminology-management, and synthesis A–C interface changes, see the [UI updates and user guide](shuyan-ui-updates-and-user-guide-20261021.md). These UI changes do not change the format identifier or version defined here. Saved project changes must be present in the selected checkpoint to travel in an exported bundle; browser drafts are not checkpoint data.

## Purpose

A checkpoint bundle is an immutable, portable representation of one selected
pipeline checkpoint. It allows an authorized collaborator to create a new
store with the same scientific content and continue from the next compatible
pipeline stage.

Live project stores and portable bundles occupy separate configured roots:

```text
application-data/
|-- stores/
`-- checkpoint-bundles/
```

The core library uses `checkpoint-bundles/` as its default exchange directory.
CLI and Interface settings will expose the directory through their shared
application configuration.

## Archive layout

```text
<project>__<phase>__v<version>__<timestamp>.lecp.zip
|-- manifest.json
|-- <bundle-name>-instruction.md
`-- payload/
    |-- state.json
    |-- studies/
    |-- claims/
    |-- fulltext/
    |-- reviews/
    `-- _audit/
```

The payload contains the files present in the selected immutable checkpoint.
The source `_checkpoints/` catalog is excluded to prevent recursive archives
and dangling local-version references.

The exporter generates the root-level instruction as a human-readable handoff
summary. It records scope, stage, owner, creation time, continuation stage,
Completion Gate, key counts, payload integrity, import commands, and the access
notice. Its filename, size, and SHA-256 are part of the manifest contract.

## Manifest contract

`manifest.json` records:

- format name and version;
- bundle ID, creation time, exporter version, optional code revision, and owner;
- source store name, project name, checkpoint phase, and checkpoint version;
- protocol scope summary and the embedded instruction identity;
- source checkpoint time, phase status, completeness, and checkpoint counts;
- protocol SHA-256;
- exporter and payload extraction-schema versions;
- downstream readiness and the recommended continuation stage;
- content profile, full-text presence, license notice, and excluded paths;
- every payload path, byte count, and SHA-256;
- aggregate payload file count, byte count, and content SHA-256.

Payload paths in the manifest are relative POSIX paths beneath `payload/`. The
instruction is a single safe Markdown filename at the archive root.

## Export invariants

An export proceeds only when:

- the requested source checkpoint exists and has a valid ledger;
- required study and claim directories agree with positive ledger counts;
- the source protocol and supported extraction schema are readable;
- the checkpoint has no nested `_checkpoints/` catalog or symbolic links;
- the payload has no known configuration or credential filenames;
- the output bundle is outside the source store and does not already exist;
- a complete post-write inspection reproduces every manifest checksum.
- the generated instruction is UTF-8 Markdown and its size and SHA-256 match
  the manifest.

The archive is written to a temporary sibling file and moved to its final name
after validation.

## Import invariants

Before extraction, the importer verifies:

- ZIP paths are relative, portable, unique under case-insensitive comparison,
  and confined to `manifest.json`, the declared instruction, and `payload/`;
- the manifest conforms to the supported format version;
- every expected payload file exists and every extra file is rejected;
- per-file and aggregate sizes and SHA-256 checksums match;
- the declared instruction exists, is UTF-8 Markdown, and matches its recorded
  size and SHA-256;
- payload `state.json` is valid;
- project name, protocol fingerprint, checkpoint phase status, phase
  completeness, and extraction-schema versions agree between the manifest and
  payload;
- the destination is a new store path.

Import extraction writes only the files enumerated by the validated manifest.
The importer then rebases `state.store_path`, rebuilds a local checkpoint
catalog at version 1, records the bundle ID and SHA-256 in lineage, writes an
import audit report, snapshots the imported store, and atomically exposes the
new destination.

## Full-text and access policy

The `complete` content profile preserves full text when the selected checkpoint
contains it so extraction and verification can continue. The manifest records
whether full text is present and carries a license notice. Bundles containing
articles must be shared through storage approved for the source licenses and
project access policy.

Application configuration, API keys, environment files, credentials, and
private keys are excluded from the format.
