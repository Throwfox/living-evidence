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

The discovery record preserves explicitly licensed landing-page locations.
The resolver follows standard PDF metadata on those pages and promotes a file
only after it passes document and identity checks; unresolved pages remain in
the manual-recovery inventory.

The resolver now adds two independent discovery routes:

- OpenAlex locations are checked after Unpaywall. Exact DOI matching, an
  explicit open license, a direct PDF, and document-level identity validation
  are required before extraction.
- The current PMC Article Dataset on AWS is checked when EFetch identifies an
  exact PMCID but its JATS package has no usable body. Version metadata, PMCID,
  PMID, DOI, license, file checksum source, and the selected article file are
  retained in the acquisition audit.

For explicitly licensed Unpaywall repository locations that expose a landing
page, the resolver reads standard `citation_pdf_url`, PDF `link` metadata, and
direct PDF anchors. Every discovered PDF still passes the same file-magic,
text-extraction, DOI/PMID/title identity, immutable-storage, and audit gates.

PMC `TDM` records receive a distinct `tdm_only` disposition. PMC documents this
code as permitting text mining while restricting redistribution. The current
portable checkpoint bundle includes source full text, so `tdm_only` candidates
remain outside automatic bundle-ready ingestion until a redistribution-safe
bundle policy is approved.

## 2026-10-26 public-source preflight

The 53 unresolved studies were checked against the new sources before the
production recovery run.

| Finding | Studies | Expected action |
| --- | ---: | --- |
| New bundle-ready PDF confirmed | 1 | McGill Scholaris exposes a valid PDF for PMID 27797785 through `citation_pdf_url`; an isolated live preflight acquired 45,821 characters and passed exact DOI, title, and first-page identity gates. |
| Additional licensed PDF link found but host blocks automation | 1 | The SDU repository exposes a PDF for PMID 42202888 and returns HTTP 403 to automated retrieval; retain the exact URL for manual upload. |
| PMC text-mining-only candidate | 2 | PMIDs 40839273 and 39283612 have current PMC Cloud plain text with `TDM` permission; retain as `tdm_only` pending bundle-policy approval. |
| OpenAlex direct-PDF candidates | 2 | These duplicate the already known Wiley and BMJ publisher locations; they add provenance without adding a new downloadable file. |

The conservative immediate expectation is **one additional automatically
recoverable study**, increasing usable full text from 56 to 57. The production
run will establish the final count and then extract claims only for newly
verified sources.

The live preflight also exposed an identity-gate edge case. The verified PDF
header contained the exact target DOI plus a shorter journal DOI token. For
unstructured PDF headers, the gate now accepts an exact target identifier when
the expected title is also present on the first page; structured JATS metadata
continues to reject conflicting article identifiers.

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

- DOI, landing-page, OpenAlex, PMC Cloud, PMC, identity, extraction, state, and
  CLI regression suite: **97 passed**.
- Focused identity, DOI, and extraction suite: **57 passed**.
- The new regression case confirms that a 403 from the first licensed PDF is
  followed by successful retrieval from a second licensed repository copy.
- A second regression case confirms that an explicitly licensed repository
  landing page can advertise a PDF that is downloaded, identity-checked, and
  stored with its landing-page lineage.
- A PMC Cloud regression case confirms recovery from versioned text when the
  exact EFetch JATS record has no body.
- Source compilation and whitespace validation completed successfully.

