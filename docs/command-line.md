# The command line

Every step of the pipeline is also a command, so a review can run from a script or on a server.
What each step does is in [The steps in detail](pipeline.md); the dry runs, caps and budgets that
guard model calls are in [Cost controls](cost-controls.md). Install first: see [Setup](setup.md).

Run the commands through the repository's virtual environment. The examples use `LE` as a short
name; it runs the same program as the `living-evidence` command.

```bash
source .venv/bin/activate
LE() { python -m living_evidence.tools.schema.cli "$@"; }
```

A project is one **slug** = one **store** = one `state.json`. The slug and store location are
chosen *before* any search.

## A full run on a new topic

The commands below are the ones used to test this release on a new topic (GLP-1 RA and fracture
risk, PubMed limited to recent publications). Every paid step has a dry run; the project budget
stops the whole run at a cap.

```bash
LE() { python -m living_evidence.tools.schema.cli "$@"; }
STORE=stores/glp1-fracture

LE init "$STORE" --query "GLP-1 RA and fracture risk"
LE intent --store "$STORE" --from protocol.json          # research question, PICOS, inclusion/exclusion, scope
LE budget --store "$STORE" --set 50                      # stop everything at $50 of model calls

LE find --query-file query.txt --store "$STORE" --config config.json --dry-run   # records found, cost
LE find --query-file query.txt --store "$STORE" --config config.json
LE acquire-fulltext --store "$STORE" --config config.json  # free: fetch open full text first ...
LE extract --store "$STORE" --config config.json --dry-run # ... so the dry run can price the extraction
LE extract  --store "$STORE" --config config.json
LE abstract-check     --store "$STORE" --config config.json --dry-run   # then without --dry-run
LE standardize-terms --store "$STORE" --config config.json --profile diabetes-drugs-fracture --dry-run
LE standardize-terms --store "$STORE" --config config.json --profile diabetes-drugs-fracture
LE classify-estimates --store "$STORE" --config config.json --dry-run
LE classify-estimates --store "$STORE" --config config.json
LE group-by-question  --store "$STORE" --config config.json      # uses the profile the project remembers
LE dashboard  --store "$STORE" && open "$STORE/dashboard.html"
```

On that topic the search returned 24 records; 11 were accepted, 6 had open full text and were
extracted (169 findings), and the whole run cost $9.40. Studies without open full text are listed
by `extract` with recovery routes; drop a PDF in `$STORE/fulltext/` to include one.

## The commands, phase by phase

```bash
source .venv/bin/activate
LE() { python -m living_evidence.tools.schema.cli "$@"; }

SLUG=glp1-cancer
STORE="stores/$SLUG"
mkdir -p "$STORE"

# Phase 0–1: intent + find/screen
LE init "$STORE" --query "glp-1 cancer"
LE intent --store "$STORE" --from /tmp/le-protocol.json     # protocol JSON w/ scope_string
LE find "glp-1 cancer" --store "$STORE" --config config.json --dry-run   # then without --dry-run
#   -> {"accepted": N, "queued": M, "rejected": R, "total": T, "trials": X}

# Phase 2–3: extract + review
LE extract --store "$STORE" --config config.json            # -> {studies_extracted, claims, needs_fulltext, …}
LE review-ui --store "$STORE" && open "$STORE/review-$SLUG.html"
LE reviews import reviews-$SLUG.json --store "$STORE"       # after marking in the UI

# Phase 4: check, standardize, classify, group (see "From findings to questions" in pipeline.md)
LE abstract-check     --store "$STORE" --config config.json --dry-run   # then without --dry-run
LE standardize-terms  --store "$STORE" --config config.json --dry-run   # then without --dry-run
LE classify-estimates --store "$STORE" --config config.json --dry-run   # then without --dry-run
LE group-by-question  --store "$STORE" --config config.json
LE dashboard     --store "$STORE" && open "$STORE/dashboard.html"

# Phase 5: living refresh (steady state)
LE refresh --store "$STORE" --config config.json            # new papers since the last run, through to the dashboard

LE status --store "$STORE" --format text                    # where are we / next action (any time)
```

- Accepted (gate-verified, judge-relevant) studies land in `stores/<slug>/studies/`; off-topic in
  `_rejected/` (with a `relevance.reason`); citation-unverifiable in `_queue/`.
- The relevance judge is **fail-OPEN** (a study is kept and marked unjudged on judge outage); the
  citation gate is **fail-CLOSED** (unverifiable → `_queue/`). Opposite roles.

## Windows (PowerShell)

The activate script lives in `Scripts\`, define `LE` as a function, and use `Invoke-Item` instead
of `open`:

```powershell
.venv\Scripts\Activate.ps1
function LE { python -m living_evidence.tools.schema.cli @args }

$SLUG = "glp1-cancer"
$STORE = "stores/$SLUG"
New-Item -ItemType Directory -Force -Path $STORE | Out-Null

# Phase 0–1: intent + find/screen
LE init $STORE --query "glp-1 cancer"
LE intent --store $STORE --from "$env:TEMP\le-protocol.json"   # protocol JSON w/ scope_string
LE find "glp-1 cancer" --store $STORE --config config.json --dry-run   # then without --dry-run

# Phase 2–3: extract + review
LE extract --store $STORE --config config.json
LE review-ui --store $STORE
Invoke-Item "$STORE\review-$SLUG.html"
LE reviews import reviews-$SLUG.json --store $STORE

# Phase 4: check, standardize, classify, group (see "From findings to questions" in pipeline.md)
LE abstract-check     --store $STORE --config config.json --dry-run   # then without --dry-run
LE standardize-terms  --store $STORE --config config.json --dry-run   # then without --dry-run
LE classify-estimates --store $STORE --config config.json --dry-run   # then without --dry-run
LE group-by-question  --store $STORE --config config.json
LE dashboard     --store $STORE
Invoke-Item "$STORE\dashboard.html"

# Phase 5: living refresh (steady state)
LE refresh --store $STORE --config config.json              # new papers since the last run, through to the dashboard

LE status --store $STORE --format text                      # where are we / next action (any time)
```

## Opening a shared project

A project can be shared as one file (`.lecp.zip`). It holds the findings, their standard terms
and estimate classes, the question groups, the dashboard and the saved model answers, so opening
it needs no model calls and no Athena download:

```bash
living-evidence checkpoint-bundle-import path/to/GLP-1-x-Cancer__dashboard__v1__….lecp.zip \
    --target-store stores/glp1-cancer
open stores/glp1-cancer/dashboard.html     # Linux: xdg-open; Windows: Invoke-Item
living-evidence status --store stores/glp1-cancer --format text
```

Nothing is extracted again on import: `extract` and `classify-estimates` dry runs on the imported
store show no calls to make, and so does `standardize-terms` once the Athena index is built.
Bundles contain article full text: share them only through storage approved for that, never
through git (`checkpoint-bundles/` is git-ignored). To make one:
`living-evidence share --store stores/<slug>`, or **Back up & share** in the web app.

## Older commands

(Older path, off the default pipeline.) `normalize --bioportal` grounds facet codes in verified
BioPortal ontology ids before the LLM fallback (needs `bioportal_api_key`; degrades to LLM-only
with a warning if absent). One-time bulk crosswalk backfill of the whole vocab:
`LE crosswalk --config config.json`. The older `normalize`, `canonicalize` and `mismatch` commands
still exist but are no longer on the main path.
