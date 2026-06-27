---
name: citation-verify
description: Validate any PMID, DOI, NBK ID, ISBN, or URL citation against authoritative sources (PubMed, Crossref, National Academies Press, NCBI Bookshelf, DOI.org) and lint markdown documents for canonical citation form. Use whenever a citation is being added to a paper, proposal, RFI response, slide deck, or /think artifact; whenever a manuscript draft or proposal needs a reference-section sanity check; or when the user pastes a PMID/DOI and asks "is this real / what is this paper?". Triggers on, "verify citation", "check this PMID", "is this DOI valid", "/cite-verify", "lint citations", "citation-verify".
---

# citation-verify

Reusable validator for the `ji0ng.bi0n` vault. Single canonical entry point for every PMID, DOI, NBK ID, ISBN, and URL the user is about to cite.

## When to invoke

- The user pastes a PMID/DOI/NBK/ISBN and asks what it is or whether it is correct.
- A skill (`/lit-search`, `/lit-extract`, `/edit`, `/think`) is about to emit a citation.
- A markdown draft (paper, proposal, RFI response) needs a citation pass before it ships.
- Reference list reconciliation: every entry must resolve to a verified record.

## Invocation forms

```bash
# Single
cite-verify "Unger 2024 JCO"
cite-verify "PMID:38564681"
cite-verify "10.1200/JCO.23.01030"

# Batch
cite-verify --batch refs.txt
echo "Unger 2024 JCO" | cite-verify --batch -

# Markdown document
cite-verify --markdown draft.md

# Lint mode (returns non-zero on FAIL violations)
cite-verify lint draft.md
cite-verify lint draft.md --format json

# Cache control
cite-verify cache stats
cite-verify cache prune
cite-verify cache invalidate --key pmid:38564681
```

Python:

```python
from citation_verify import verify, verify_batch, lint_file, format_citation

rec = await verify("Unger 2024 JCO")
records = await verify_batch(["PMID:38564681", "10.1038/nbt.2786"])
violations = await lint_file("draft.md")
```

Other skills add the skill dir to `sys.path`:

```python
import os, sys, pathlib
VAULT = pathlib.Path(os.environ.get(
    "OBSIDIAN_VAULT",
    "/Users/bianjiang/Library/Mobile Documents/iCloud~md~obsidian/Documents/ji0ng.bi0n",
))
sys.path.insert(0, str(VAULT / ".claude/skills/citation-verify"))
from citation_verify import verify, verify_batch
```

## Status semantics

- `verified` — high-confidence match
- `metadata_mismatch` — supplied year/pages/title/journal disagree with canonical; `diff` populated
- `inferred` — DOI registered (via doi.org HEAD) but no metadata; treat as unverified for output
- `missing` — no upstream returned a hit; resolve or drop the cite
- `stub` — input unparseable; debugging only

Facts about the publication live in `canonical.publication_type` and include: `Journal Article`, `Book`, `Chapter`, `Preprint`, `Retracted Publication`, `Corrigendum`, `Expression Of Concern`, `Withdrawn`. Callers branch on these for editorial decisions.

## Output gates (enforced by vault CLAUDE.md hard rule)

| Status / type flag | Action |
|---|---|
| `verified` | Cite freely |
| `Retracted Publication` in `publication_type` | Do not cite without explicit user OK |
| `Corrigendum` (when query was the corrigendum) | Default = swap to original; `--prefer-corrigendum` keeps |
| `Preprint` | Annotate `(preprint)` + confirm with user |
| `Expression Of Concern` | Surface notice; user decides |
| `metadata_mismatch` | Fix the cite to match canonical before shipping |
| `inferred` / `missing` / `stub` | BLOCK output |

## Canonical inline form (enforced by `cite-verify lint`)

Authoritative spec: **vault `CLAUDE.md` § Citation Verification → Canonical inline form**. Summary:

- Inline, every appearance, clickable wrapped link with a *plain* identifier: `[Author Year (PMID:nnnnnnnn)](https://pubmed.ncbi.nlm.nih.gov/nnnnnnnn/)`. By scheme the wrapping URL must resolve to that id: DOI → `https://doi.org/<doi>`, NBK → `https://www.ncbi.nlm.nih.gov/books/<NBKid>/`, URL → the URL itself. Prefer PMID when available.
- DOI/URL with parens (e.g., `10.1002/(SICI)...`) break the parser — percent-encode `(`→`%28`, `)`→`%29` in both the bracket identifier and the wrapping URL.
- Identifier on every mention — no label-only `[Author Year]` (bare labels free-resolve to the wrong paper → V3 collision)
- Never nest the link inside the identifier (`(PMID:[n](url))` breaks the parser); the link wraps the outer cite
- ASCII (de-accented) author in the bracket label; accents kept only in reference-list display text
- One Author-Year label resolves to exactly one canonical record per document; disambiguate collisions with the journal (`[Zhang 2025, Nat Aging (PMID:...)](...)`)
- References: numbered canonical label line + indented NLM continuation with a clickable source link; every entry cited at least once inline

## Files

- `DESIGN.md` — full architectural spec
- `PLAN.md` — 32-task implementation plan
- `citation_verify/` — Python package
- `scripts/cite-verify` — CLI entry point (symlinked into `<vault>/tools/cite-verify`)
- `scripts/setup_cache_dir.sh` — verify iCloud cache exclusion
- `scripts/fetch_nlm_journals.py` — refresh generated NLM journal abbreviation table annually from the public Medline list
- `tests/` — unit (offline) + live (`pytest -m live`) tiers
- `evals/` — seed eval suite + regression baseline
- `<vault>/.cache/citation-verify/cache.db` — SQLite cache (iCloud-excluded)

## Live verification chain

1. **Cache** — `<vault>/.cache/citation-verify/cache.db` keyed by `pmid:`/`doi:`/`nbk:`/`isbn:`/`sha:`
2. **NCBI E-utilities** — PMID-direct → DOI-field (often empty, fall through) → title+author+year search; corrigendum swap; retraction flag; mid-chain handoff to Bookshelf when journal field embeds NBK ID
3. **Crossref** — DOI direct or title+author; polite-pool User-Agent with mailto; preprint detection via `posted-content` type
4. **NAP** — `10.17226/*` prefix only; HTML scrape of `nap.nationalacademies.org`
5. **NCBI Bookshelf** — ESearch by NBK ID or ISBN → esummary (parses `bookinfo` field) → HTML scrape fallback
6. **DOI.org HEAD** — confirms DOI is registered; 403 paywall still counts as valid; no metadata

Each source acquires a token-bucket rate limit (10/s NCBI with key, 50/s Crossref, 5/s others). In-flight deduplication via `asyncio.Event` per cache_key prevents parallel-batch redundant requests.
