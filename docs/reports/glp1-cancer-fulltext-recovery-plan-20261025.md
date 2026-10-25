# GLP-1 cancer full-text recovery plan

## Current inventory

The paired regression run contains 109 accepted studies. Fifty-six studies have
an identity-verified, usable full-text source. Fifty-three studies require a
new source before extraction can proceed. Every unresolved study has both a
PMID and DOI.

| Current disposition | Studies | Meaning | Next route |
| --- | ---: | --- | --- |
| `access_denied` | 2 | Unpaywall supplied an explicitly licensed PDF URL and the host returned HTTP 403. | Retry every distinct licensed Unpaywall location; use an authorized browser or library copy when automated access remains blocked. |
| `oa_landing_only` | 6 | Unpaywall identified an explicitly licensed landing page without a direct PDF URL. | Review the landing page for an authorized article file and ingest it through Manual PDF drop-in. |
| `invalid_fulltext` | 7 | The exact PMC record matched PMID and DOI, while the returned XML package lacked machine-readable body content. | Obtain an authorized PDF or repository manuscript and retain the PMC audit result. |
| `license_ambiguous` | 10 | An online location existed and its license was insufficiently explicit for automated ingestion. | Confirm license evidence or obtain an authorized institutional copy. |
| `closed_access` | 28 | Unpaywall reported no open-access location. | Use institutional library access, interlibrary loan, or an author-supplied manuscript. |

The companion manifest
`glp1-cancer-fulltext-recovery-manifest-20261025.csv` lists all 53 studies with
PMID, DOI, title, priority, recommended route, and fields for recording source,
license, identity verification, and reviewer notes.

## Implemented resolver improvement

The DOI open-access resolver now preserves every distinct, explicitly licensed
PDF location returned by Unpaywall. Extraction tries the locations in ranked
order and continues after a missing file, access denial, malformed document,
empty PDF, or identity failure. Each attempt records its candidate number,
total candidate count, URL, license, host type, version, disposition, and error.

The discovery record also preserves explicitly licensed landing-page locations
for manual recovery. Landing pages remain outside automated extraction until a
usable article artifact and identity check are available.

## Recovery workflow

1. Refresh Unpaywall metadata for the 53 unresolved DOIs using the project's
   configured contact address.
2. Run extraction once with the alternate-location resolver. A newly verified
   source enters immutable full-text storage and receives `extraction_pending`.
3. Complete claim extraction for each newly recovered study. The source becomes
   complete only after claims are persisted successfully.
4. Work through the remaining priority-1 landing-page cases and upload
   authorized PDFs through Manual PDF drop-in.
5. Resolve the priority-2 license and PMC-body cases through rights review and
   institutional access.
6. Route the priority-3 closed-access cases through library or author-request
   workflows.
7. Reconcile the final counts to 109 studies and publish a disposition for
   every unresolved record.

## Acceptance criteria

- Every accepted study has one final full-text disposition.
- Automated acquisition accepts only exact-identity sources with an explicit
  open license.
- Every network candidate and failure remains in the run-scoped audit.
- Alternate locations continue after a candidate-specific failure.
- New sources are versioned, checksum-protected, and marked pending until their
  extraction finishes.
- Closed, ambiguous, and manually recoverable cases remain visible in the
  recovery manifest.
- Counts reconcile to 109 accepted studies after each recovery run.

## Validation completed

- DOI discovery, full-text resolution, identity, and PDF-ingestion suite:
  **81 passed, 1 skipped**.
- The new regression case confirms that a 403 from the first licensed PDF is
  followed by successful retrieval from a second licensed repository copy.
- Source compilation and whitespace validation completed successfully.

