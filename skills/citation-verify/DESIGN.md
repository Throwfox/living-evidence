---
created: 2026-05-23
updated: 2026-05-23
status: design-approved
skill: citation-verify
---

# citation-verify — Design Specification

Reusable citation-validation skill for the `ji0ng.bi0n` Obsidian vault. Consolidates ad-hoc citation work currently scattered across `/lit-search`, `/lit-extract`, `/paper-edit`, `/proposal-edit`, `/dd`, and ad-hoc `/think` sessions into one canonical validator.

## Goals

- One authoritative entry point for all PMID, DOI, NBK ID, and URL verification across the vault.
- Multi-source fallback chain (NCBI E-utilities → Crossref → National Academies Press → NCBI Bookshelf → DOI.org HEAD → inferred) that handles journal papers, books, policy documents, preprints, and conference proceedings.
- Surface-only correction policy: validator returns canonical record + diff, never auto-replaces; caller decides.
- Markdown lint pass with canonical-form enforcement, integrated into the existing `tools/lint_vault_sections.py` linter.
- Vault-wide hard rule (CLAUDE.md + AGENTS.md) that blocks output of unverified citations.

## Non-Goals

- Full bibliography management (no replacement for Zotero/BibTeX workflows).
- Multi-document citation graph analysis across the whole vault (single-doc and single-citation only).
- Retraction Watch CSV ingest (deferred; PubMed `<PublicationType>Retracted Publication</PublicationType>` covers the 95% case in v1).
- Auto-detection of citation drift in already-shipped manuscripts (manual `cite-verify lint` invocation only).

## Decisions Made During Brainstorming

| Question | Decision |
|---|---|
| v1 scope | Full build, one shot |
| Cache location | `<vault>/.cache/citation-verify/cache.db` (vault-local, iCloud-synced with WAL/SHM excluded) |
| Call convention | Both CLI (`cite-verify`) + importable Python module (`citation_verify`) |
| Auto-correct policy | Surface only, never auto-replace; caller decides |
| Retraction detection | PubMed `<PublicationType>` + `<CommentsCorrectionsList>` only; Retraction Watch deferred |
| Default bibliography style | NLM (PubMed-native); `--style ama|vancouver|apa|nlm` override |
| Inline-citation formats supported | Bracketed Author-Year (with or without identifier) + numeric-with-enrichment (legacy) |
| Canonical in-document form | `[Author Year (PMID:nnn)]` on first appearance, `[Author Year]` subsequent |
| Vault-wide enforcement | `cite-verify lint <path>` + `tools/lint_vault_sections.py --check citations` integration |
| Batch concurrency | Async with rate-limited token bucket (10 req/s NCBI, 50 req/s Crossref) |
| Architecture style | Layered modules (parsers / sources / verifier / formatters) + thin CLI |

## Skill Layout

```
.claude/skills/citation-verify/
├── SKILL.md                  # skill prose, triggers, usage examples
├── DESIGN.md                 # this file
├── citation_verify/          # importable Python package
│   ├── __init__.py           # re-exports verify(), verify_batch(), lint_file(), format_citation()
│   ├── models.py             # CitationQuery, CanonicalRecord, VerificationRecord (pydantic)
│   ├── parsers/
│   │   ├── __init__.py
│   │   ├── string_parser.py  # free-form → CitationQuery
│   │   ├── markdown_parser.py# inline [Author Year (PMID:...)], numeric [1], ref-list
│   │   └── identifier.py     # PMID / DOI / NBK ID regex extractors
│   ├── sources/
│   │   ├── __init__.py
│   │   ├── pubmed.py
│   │   ├── crossref.py
│   │   ├── nap.py            # 10.17226/* resolver
│   │   ├── bookshelf.py      # NCBI Bookshelf NBK lookup
│   │   └── doi_org.py        # HEAD / redirect fallback
│   ├── verifier.py           # fallback chain orchestration
│   ├── cache.py              # SQLite I/O, TTL policy
│   ├── ratelimit.py          # token bucket per source
│   ├── lint.py               # markdown lint pass
│   ├── cli.py                # argparse entry point
│   └── formatters/
│       ├── __init__.py
│       ├── nlm.py            # default
│       ├── ama.py
│       ├── vancouver.py
│       └── apa.py
├── scripts/
│   └── cite-verify           # #!/usr/bin/env python3 wrapper → citation_verify.cli:main
├── tests/
│   ├── test_seed_citations.py
│   ├── test_seed_lint.py
│   ├── test_parsers.py
│   ├── test_sources.py
│   ├── test_verifier.py
│   ├── test_cache.py
│   ├── test_ratelimit.py
│   ├── test_formatters.py
│   ├── test_lint.py
│   ├── test_errors.py
│   ├── test_integration_lit_search.py
│   ├── test_integration_paper_edit.py
│   └── fixtures/
├── evals/
│   ├── seed_citations.json
│   ├── run_eval.py
│   └── baseline.json
└── .cache/                   # gitignored, holds cache.db + quarantine/
```

`cite-verify` CLI symlinked into `<vault>/tools/` for shell discovery.

## Data Models

```python
# citation_verify/models.py

class CitationQuery(BaseModel):
    """Normalized input. Parsers emit this; verifier consumes."""
    raw: str
    hints: dict = {}                  # extracted: pmid, doi, nbk_id, author, year, journal, title, label
    prefer_corrigendum: bool = False
    source_path: Optional[Path] = None
    source_line: Optional[int] = None


class CanonicalRecord(BaseModel):
    """Verified metadata for one publication."""
    pmid: Optional[str]
    doi: Optional[str]
    nbk_id: Optional[str]
    title: str
    authors: list[str]                # "Last FM" form, full list
    journal: Optional[str]
    container_title: Optional[str]    # books/proceedings
    year: int
    volume: Optional[str]
    issue: Optional[str]
    pages: Optional[str]
    publication_type: list[str]       # ["Journal Article"], ["Book"], ["Retracted Publication"], ["Preprint"]
    url: Optional[str]


class VerificationRecord(BaseModel):
    """Verification outcome — confidence and provenance only.
    Facts about the paper itself live in CanonicalRecord.publication_type."""
    query: CitationQuery
    status: Literal["verified", "metadata_mismatch", "inferred", "missing", "stub"]
    canonical: Optional[CanonicalRecord]
    source_of_truth: Optional[Literal["pubmed", "crossref", "nap", "bookshelf", "doi_org", "cache"]]
    confidence: Literal["high", "medium", "low"]
    warnings: list[str]
    diff: Optional[dict]              # supplied → canonical, when fields differ
    cache_hit: bool
    fetched_at: datetime
    formatted: dict[str, str] = {}    # {"nlm": "...", "ama": "..."} on demand
```

**Design decision (Codex review):** Retraction, corrigendum, preprint, withdrawal, expression-of-concern are properties of the publication itself (the *fact*), not of the verification run. They live in `CanonicalRecord.publication_type` as one or more of: `"Journal Article"`, `"Book"`, `"Preprint"`, `"Retracted Publication"`, `"Retraction Of Publication"`, `"Corrigendum"`, `"Expression Of Concern"`, `"Withdrawn"`. Callers branch on `canonical.publication_type` for editorial decisions; `VerificationRecord.status` answers only "did we verify it, and how confident."

**VerificationRecord status semantics:**

| Status | Meaning |
|---|---|
| `verified` | Upstream returned a definitive match; all queried fields agree |
| `metadata_mismatch` | ID resolves but supplied year/pages/journal/title disagree with canonical; `diff` populated |
| `inferred` | An identifier was extracted (e.g., DOI parsed from input) and confirmed registered via doi.org HEAD, but no upstream returned full metadata; `canonical` partially populated from parser hints, `confidence: low` |
| `missing` | Query parsed (some hints extracted) but no upstream returned a hit; `canonical: null`, `confidence: low` |
| `stub` | Input unparseable: no identifier extracted, no title/author/year hints recoverable; `canonical: null`, debugging-only |

**`inferred` vs `stub` boundary:**
- `inferred` = "we know what paper you mean, but couldn't fetch metadata"
- `stub` = "we couldn't even tell what paper you mean"

## Verification Chain

Single function `verifier.verify(query: CitationQuery) -> VerificationRecord`. Walks sources in order, stops at first verified hit.

```
verify(query):
  1. Cache lookup
       hit + fresh (TTL OK)  → return record with cache_hit=True
       hit + stale           → use as warm hint, continue to step 2
       miss                  → continue

  2. NCBI E-utilities (pubmed.py)
       if query.hints.pmid: efetch by PMID
       elif query.hints.doi: esearch "<doi>[doi]" (often empty — fall through);
                             then esearch by title+author+year (mandatory fallback);
                             if multiple PMIDs returned: rank by year descending,
                             then prefer publication_type NOT IN
                             ("Corrigendum", "Erratum", "Comment", "Letter").
                             First survivor wins.
       elif title + author + year present: esearch title-keyword + author + year
       else: skip
       on hit:
         parse PubMed XML
         set canonical.publication_type from <PublicationTypeList>
         scan <CommentsCorrectionsList>:
           if RefType="ErratumFor": hit is the correction itself.
             Unless query.prefer_corrigendum: refetch the original PMID from
             <PMID> in the correction record and use that as canonical.
             Append "Corrigendum" to publication_type only if user wanted it.
           if RefType="RetractionOf": hit is the retraction notice (skip; treat
             retraction itself as a metadata flag, not a citable paper).
           if RefType="RetractionIn": hit IS retracted. Append "Retracted Publication"
             to publication_type. Add warning with retraction PMID + DOI.
           if RefType="ExpressionOfConcernIn": append "Expression Of Concern" to
             publication_type. Add warning with notice PMID + DOI.
         if PubMed record's <Article><Journal> is a Bookshelf-linked record:
           handoff to bookshelf.py with the embedded NBK ID; treat that as
           canonical source instead of trying to format as a journal article.
         compare canonical fields to query.hints → set diff + status=metadata_mismatch
           on disagreement (title comparison uses NFKD-normalized + lowercased +
           subtitle-truncated form; author comparison uses last-name + first-initial only).
         return record with source_of_truth=pubmed

  3. Crossref (crossref.py)
       Send User-Agent header "citation-verify/<ver> (mailto:bianji@iu.edu)"
       to use Crossref polite pool (higher rate limit, no API key needed).
       Optional: if config.json has crossref.plus_api_key, send as Authorization
       header for Plus pool. v1 ships with polite pool only.
       if query.hints.doi: GET api.crossref.org/works/{doi}
       elif title + author present: GET works?query.bibliographic=...&query.author=...&rows=5
       on hit:
         build CanonicalRecord from Crossref schema
         if Crossref type == "posted-content": append "Preprint" to publication_type
         return record with source_of_truth=crossref

  4. NAP resolver (nap.py)
       if doi startswith "10.17226/": GET https://nap.nationalacademies.org/catalog/{nbk_or_isbn}
       parse <meta> tags for title/authors/year/publisher
       publication_type = ["Book"]
       return record with source_of_truth=nap

  5. NCBI Bookshelf (bookshelf.py)
       if query.hints.nbk_id OR title looks like IOM/NASEM book OR mid-chain handoff:
       efetch db=books, parse BookDocument XML
       publication_type = ["Book"] (+ "Chapter" if chapter-level NBK)
       return record with source_of_truth=bookshelf

  6. DOI.org fallback (doi_org.py)
       if query.hints.doi: HEAD https://doi.org/{doi}, follow redirects, max 5
       2xx or 3xx (including 403 paywall) → DOI registered, but no metadata
       canonical = partial record built from query.hints
       return record with status=inferred, source_of_truth=doi_org, confidence=low

  7. All sources exhausted
       if any hints survived: canonical = partial from hints, status=inferred
       else: canonical=None, status=missing OR stub (stub if no identifier+title+author/year)
       confidence=low, warnings=["no upstream verified"]

After any verified return: cache.write(record)
```

**Cross-cutting concerns:**

- **Rate limiting** — `ratelimit.acquire("pubmed")` before NCBI (10/s with key, 3/s without); `ratelimit.acquire("crossref")` before Crossref (50/s polite pool). Token bucket is a **module-level singleton**: same bucket whether called via CLI or Python module in the same process. Persists across `verify()` and `verify_batch()` calls.
- **In-flight deduplication** — `verify_batch()` builds an `asyncio.Event` keyed on the resolved `cache_key` *before* any network call. A second coroutine asking for the same key awaits the event instead of firing a parallel request. Prevents check-then-act race that would double-charge API quota and produce conflicting cache writes.
- **Cache writes during batch** — wrapped in SQLite transaction with `INSERT OR REPLACE` semantics, keyed on `cache_key`. The in-flight dedup above means only one writer per key per batch.
- **Retries** — 3-retry exponential backoff (1s, 2s, 4s) on 5xx + connection errors. 4xx returns immediately. Exceptions: 429 honors `Retry-After` then 60s backoff; 403 on `doi.org/{doi}` is *not* failure (DOI registered, content paywalled).

## Markdown Parser + Canonical-Form Lint

**Inline patterns (regex-detected, priority order):**

1. **Bracketed Author-Year with identifier** — `[Unger 2024 JCO (PMID:38564681)]`, `[IOM 2010 (DOI:10.17226/12900)]`, `[NCCN Guidelines (URL:nccn.org/...)]`
   Pattern: `\[([^\]]+?)\s*\((PMID|DOI|URL|NBK):\s*([^)]+)\)\]`

2. **Bracketed Author-Year, no identifier (subsequent reference)** — `[Unger 2024 JCO]`, `[IOM 2010; NASEM 2021]` (multi-cite, split on `;`)
   Pattern: `\[([A-Z][\w\s&-]+\s\d{4}[^\]]*)\]`

3. **Numeric with enrichment (legacy proposal-edit)** — `[1] (PMID:12345678)`, `[2] (DOI:10.xxxx/...)`; reconcile `[1]` → first matching ref-list entry numbered "1".

4. **Bare numeric `[1]`, `[2]`** — requires References section for reconciliation.

**References section detection:** heading `## References` OR `## Bibliography` OR `## Citations`. Lines parsed as ref-list entries (one cite per line, or numbered block).

**Lint rules:**

| ID | Severity | Rule |
|---|---|---|
| V1 | FAIL | First appearance of an inline label must include an identifier |
| V2 | FAIL | Identifier must resolve via the verification chain |
| V3 | FAIL | Same Author-Year label across the doc must resolve to the same canonical record |
| V4 | FAIL | References section: every entry must resolve |
| V5 | WARN | References section: every entry cited at least once inline (orphan check) |
| V6 | FAIL | Inline label without ref-list entry when ref-list exists (broken pointer) — implemented |
| V7 | FAIL | Numeric `[1]` format requires a numbered ref-list; mixed numeric + Author-Year fails — implemented |
| V8 | WARN | Retracted publication cited (sometimes legitimate) |
| V9 | WARN | Corrigendum cited where original exists (suggested swap) |
| V10 | WARN | Preprint cited where peer-reviewed version exists (matched by title + DOI prefix) |

**Sample lint report:**
```
docs/foo.md: 3 violations, 2 warnings
  L42 V1   [Unger 2024 JCO] first appearance lacks identifier
  L58 V2   [Smith 2019 (PMID:99999999)] does not resolve
  L91 V3   label "Hay 2014" resolves to PMID:24406927 and PMID:24406928
  L73 W8   PMID:30445524 is a retracted publication (suggest PMID:29394327)
```

`--migrate --interactive` walks each violation, prompts the user to accept the canonical record + auto-rewrite the inline form (canonical template `[Author Year (PMID:nnn)]`). Uses the same human-in-loop pattern as `tools/lint_vault_sections.py --migrate --interactive`.

**Vault linter integration:** `tools/lint_vault_sections.py --check citations` imports `citation_verify.lint` and runs across all `.md` files matching existing section-conventions scope. Same exemptions: `JOURNALS/**`, `TEMPLATES/**`, `KNOWLEDGE/raindrop.io/**`, KNOWLEDGE-NOTE files.

```bash
python tools/lint_vault_sections.py --check sections,citations --report
```

## Caching

**Storage:** SQLite at `<vault>/.cache/citation-verify/cache.db`. WAL mode.

**iCloud exclusion strategy** (Codex flagged WAL/SHM eviction risk):
1. Cache lives under `<vault>/.cache/` — leading-dot dir, which macOS Finder + iCloud Drive treat as hidden and exclude from sync by default.
2. Belt-and-suspenders: rename the directory to `.cache.nosync/` if the leading-dot exclusion proves unreliable. macOS iCloud respects the `.nosync` suffix on directories.
3. The `.icloudignore` plan is dropped — it is unreliable for SQLite sidecars on macOS file-provider iCloud.
4. Verify exclusion on first run: `sqlite3 .cache/citation-verify/cache.db "PRAGMA journal_mode=WAL"`, write a row, then check that `cache.db-wal` and `cache.db-shm` are NOT showing iCloud sync icons in Finder. If they are, fall back to `.cache.nosync/`.
5. Setup script `scripts/setup_cache_dir.sh` does this verification on first run and prints which exclusion path it ended up using.

**Schema:**

```sql
CREATE TABLE records (
    cache_key       TEXT PRIMARY KEY,    -- canonical key (resolution order below)
    pmid            TEXT,
    doi             TEXT,
    nbk_id          TEXT,
    status          TEXT NOT NULL,
    canonical_json  TEXT,                -- CanonicalRecord serialized
    source_of_truth TEXT,
    confidence      TEXT,
    warnings_json   TEXT,
    fetched_at      TEXT NOT NULL,       -- ISO-8601 UTC
    ttl_days        INTEGER NOT NULL,
    publication_type TEXT                -- denormalized for TTL policy
);
CREATE INDEX idx_pmid ON records(pmid) WHERE pmid IS NOT NULL;
CREATE INDEX idx_doi  ON records(doi)  WHERE doi  IS NOT NULL;
CREATE INDEX idx_nbk  ON records(nbk_id) WHERE nbk_id IS NOT NULL;

CREATE TABLE query_resolutions (
    query_hash      TEXT PRIMARY KEY,    -- sha256(normalized query string)
    cache_key       TEXT NOT NULL REFERENCES records(cache_key),
    resolved_at     TEXT NOT NULL
);
```

**`cache_key` resolution order:** `pmid:{id}` → `doi:{id}` → `nbk:{id}` → `sha256(title+year+first_author)`.

**TTL policy:**

| Record type | TTL |
|---|---|
| Journal paper (verified) | 90 days |
| Preprint | 30 days (may get peer-reviewed version → flip status) |
| Book / NAP / Bookshelf | 365 days |
| Retracted | never expire (sticky flag) |
| Corrigendum / metadata_mismatch | never expire (correction is stable) |
| Missing / inferred / stub | 7 days (re-try soon, might appear) |

**Lookup flow inside `verify()`:**
1. Build `cache_key` from `query.hints` (if any identifier).
2. Also build `query_hash` from normalized query string.
3. `SELECT` by `cache_key`, fall back to `query_hash` → `cache_key`.
4. If `fetched_at + ttl_days > now`: return record, `cache_hit=True`.
5. If stale: keep record as warm hint, continue verification; on success overwrite row.

**Cache subcommands:**

```
cite-verify cache stats         # total rows, hit rate last N days, retraction count
cite-verify cache prune --stale # delete expired
cite-verify cache invalidate <pmid|doi|all>
cite-verify cache export <path> # JSON dump for backup
```

## CLI + Python Module Surface

**Python (importable by other skills):**

```python
from citation_verify import verify, verify_batch, lint_file, format_citation

rec: VerificationRecord = verify("Unger 2024 JCO")
rec = verify("PMID:38564681")
rec = verify("10.1200/JCO.23.01030")

records: list[VerificationRecord] = verify_batch([
    "Unger 2024 JCO",
    "Hay 2014 Nat Biotechnol",
    "PMID:33022716",
])

records, violations = lint_file("path/to/draft.md", style="nlm")

nlm_str: str = format_citation(rec.canonical, style="nlm")
```

**Path bootstrap pattern** (used by `/lit-search`, `/paper-edit`, etc.):

```python
import sys, pathlib, os
VAULT = pathlib.Path(os.environ.get(
    "OBSIDIAN_VAULT",
    "/Users/bianjiang/Library/Mobile Documents/iCloud~md~obsidian/Documents/ji0ng.bi0n",
))
sys.path.insert(0, str(VAULT / ".claude/skills/citation-verify"))
from citation_verify import verify, verify_batch
```

**CLI surface (`cite-verify`):**

```
cite-verify <citation>                          # single, default JSON to stdout
cite-verify --batch <file>                      # one cite per line
cite-verify --batch -                           # read stdin
cite-verify --markdown <doc.md>                 # parse + verify all inline cites + ref-list

cite-verify lint <path>                         # path = file OR directory (recursive)
cite-verify lint <path> --format report|json
cite-verify lint <path> --migrate --interactive

cite-verify cache stats|prune|invalidate|export

cite-verify --style nlm|ama|vancouver|apa       # default nlm
cite-verify --no-cache                          # bypass cache, force re-fetch
cite-verify --concurrency N                     # override default rate-limit pool size
cite-verify --prefer-corrigendum                # rare; default returns original
cite-verify --verbose                           # show fallback-chain steps to stderr
```

**Default output (single cite, JSON to stdout):**

```json
{
  "status": "verified",
  "pmid": "38564681",
  "doi": "10.1200/JCO.23.01030",
  "title": "Patterns of Trial Enrollment...",
  "authors": ["Unger JM", "...", "..."],
  "journal": "J Clin Oncol",
  "year": 2024,
  "volume": "42",
  "issue": "13",
  "pages": "1488-1500",
  "publication_type": ["Journal Article"],
  "source_of_truth": "pubmed",
  "confidence": "high",
  "cache_hit": false,
  "warnings": [],
  "formatted": {
    "nlm": "Unger JM, ... Patterns of Trial Enrollment... J Clin Oncol. 2024;42(13):1488-1500. doi:10.1200/JCO.23.01030. PMID: 38564681."
  }
}
```

## Cross-Skill Integration

Concrete touch points for each consumer skill. Integration is a follow-up PR per skill, independently revertible. v1 ships the skill + tests + docs only.

**`/lit-search`** — two phases:
- Phase 4 dedup/verify: after pooling records, call `verify_batch([rec.doi or rec.pmid for rec in pool])`. Use returned canonical to backfill missing fields (volume, pages, full author list). Flag retracted papers.
- Phase 7 PRISMA writeup: every row already verified.
- Edit `lit-search/SKILL.md` to remove manual PubMed-fetch prose; replace with `citation_verify.verify_batch()` reference.

**`/lit-extract`** — every paper extracted has a reference list. After extraction, `verify_batch()` it. Surface unresolved or retracted refs in the human-review prompt.

**`/paper-edit`** — new Phase 4b "Citation verification pass":
- `lint_file(draft_path) → list of violations`.
- Walk violations one at a time.
- For each, show original cite, canonical record, NLM-formatted suggestion, retraction/corrigendum flag, link to PubMed page.
- User confirms swap → write edit using canonical template `[Author Year (PMID:nnn)]`.

**`/proposal-edit`** — rewrite current Phase 4 ("Lightweight Citation Check") to call `citation_verify`:
- Replace ad-hoc PubMed prose rules in `proposal-edit/SKILL.md` lines 130–179 with `citation_verify` invocation.
- Keep explicit `✅ verified-this-session` vs `⚠️ unverified-pending-fetch` annotation, drive it from `VerificationRecord.status`.

**`/dd` and ad-hoc `/think`** — no skill-level change. Use CLI: `cite-verify "Unger 2024 JCO"` or `cite-verify --markdown draft.md`.

**Vault linter** — `tools/lint_vault_sections.py --check citations` flag imports `citation_verify.lint`.

**FDA RFI + future `/think` artifacts** — production step shells out to `cite-verify --batch` over inline labels. Any `inferred`/`missing` blocks artifact completion until resolved or explicitly waived.

**Integration rollout order:**
1. Vault linter wiring (lowest risk, additive)
2. `/proposal-edit` Phase 4 rewrite (highest payoff)
3. `/paper-edit` Phase 4b
4. `/lit-search` Phase 4 + 7
5. `/lit-extract` reference-list pass

## Global Vault Rules — CLAUDE.md + AGENTS.md

Identical block inserted into both files so Claude Code and Codex agents follow the same policy.

```markdown
## Citation Verification — Hard Rule

Never cite a PMID, DOI, NBK ID, or URL without running it through `citation_verify`.
Applies to every output that includes a citation: proposals, papers, reviews,
RFI responses, /think artifacts, /dd memos, slide decks, emails.

### Mandatory invocation
- Single citation: `cite-verify "<citation>"` (CLI) or `verify(s)` (Python).
- Bulk: `cite-verify --batch <file>` or `verify_batch([...])`.
- Markdown draft: `cite-verify --markdown <doc.md>` before declaring the draft done.

### Acceptance gates
- `status: verified` → cite freely.
- `status: corrigendum` → swap to original PMID unless user explicitly wants the corrigendum.
- `status: retracted` → do NOT cite without explicit user acknowledgment, even if the
  paper is being cited for its retraction.
- `status: preprint` → cite with `(preprint)` annotation and explicit user OK.
- `status: metadata_mismatch` → fix the cite to match canonical before shipping.
- `status: inferred` / `confidence: low` → BLOCK output. Resolve before continuing.
- `status: missing` → BLOCK output. Find correct identifier or drop the cite.

### Canonical inline form (enforced by `cite-verify lint`)
- First appearance in a document: `[Author Year (PMID:nnn)]` or `[Author Year (DOI:...)]`
  or `[Author Year (URL:...)]`.
- Subsequent: `[Author Year]` is sufficient (label-only).
- One Author-Year label resolves to exactly one canonical record per document.
- References section, if present, must have full NLM-formatted entries with
  PMID/DOI/URL, and every entry must be cited at least once inline.

### Lint command
- Per-document: `cite-verify lint <path>`
- Vault-wide: `python tools/lint_vault_sections.py --check citations --report`
- Exemptions: same as section-conventions linter (`JOURNALS/**`, `TEMPLATES/**`,
  `KNOWLEDGE/raindrop.io/**`, KNOWLEDGE-NOTE files).

### Cache semantics
- Cache at `<vault>/.cache/citation-verify/cache.db`.
- A `cache_hit: true` record is still verified — trust it.
- Force re-fetch with `--no-cache` when upstream changed (rare).

### Hard refusal
Never write a PMID/DOI from memory or inference. Never copy a citation from one
manuscript to another without re-verifying. If `citation_verify` is unreachable
(no network), say so explicitly and refuse to emit unverified citations.
```

Add memory entry `feedback_citation_verification_mandatory.md` after shipping, to preserve the rule across sessions even if CLAUDE.md is restructured.

## Error Handling

Single principle: **never silently emit unverified output**. Errors degrade gracefully but always surface.

| Failure | Behavior |
|---|---|
| Network unreachable | All sources skip → `status: missing`, warning lists which source failed. No negative caching. |
| HTTP 5xx | 3 retries exponential backoff (1s, 2s, 4s). After exhausted: skip source, continue chain. |
| HTTP 429 | Honor `Retry-After`; if absent, backoff 60s and retry once. After: skip source. |
| HTTP 4xx (other than 429) | Skip source immediately. **Exception:** 403 on `doi.org/{doi}` direct GET is not failure — DOI valid; downgrade to `confidence: medium` and continue. |
| Malformed XML/JSON | Log full response to `<vault>/.cache/citation-verify/quarantine/{timestamp}.raw`, skip source. |
| NCBI API key missing | Use no-key endpoint at 3 req/s. Warn once per session. Don't crash. |
| `config.json` unreadable | Crash with clear error. Never fall back to env vars or hardcoded keys. |
| Cache corruption | Move corrupted file to `cache.db.corrupted.{timestamp}`, recreate empty DB, warn. Continue without cache. |
| Parser ambiguity | Return `status: stub` with `warnings: ["could not parse: <input>"]`. |
| Two upstreams disagree | Trust PubMed > Crossref > NAP > Bookshelf > doi.org. Record disagreement in `warnings`. |
| `--prefer-corrigendum` but only original found | Return original, warn that corrigendum requested but not found. |
| Concurrent batch hits rate limiter | Block on token bucket. No drops, no errors. |
| Async cancellation (Ctrl-C) | Flush completed records to cache, return partial list, exit cleanly. |

**Logging surface:**
- `--verbose`: JSON-lines warnings/errors to stderr.
- Default: plain text to stderr.
- `--quiet`: suppress stderr except fatal.
- No log files written by default. Quarantine dir is the exception.

**Test coverage requirement:** every row above has at least one test in `test_errors.py` using `respx` to stub HTTP and `tmp_path` for cache.

## Testing Strategy

**Tier 1 — Unit tests (offline, fast, default in CI):**

```
test_parsers.py        # string + markdown regex coverage
test_sources.py        # each source mocked via respx (incl. doi.org HEAD path)
test_verifier.py       # fallback chain coverage when source N misses
test_cache.py          # SQLite I/O, TTL, schema migration
test_ratelimit.py      # token bucket math
test_in_flight_dedup.py# asyncio.Event keyed on cache_key, parallel-batch race
test_formatters.py     # NLM/AMA/Vancouver/APA byte-for-byte against fixtures
test_lint.py           # V1–V10 violations on sample markdown docs
test_errors.py         # one test per row of error-handling table
test_disambiguation.py # NFKD normalize, subtitle truncation, author last-name+initial
```

Fixtures: real PubMed XML + Crossref JSON + NAP HTML captured once from the 13 seed citations. `respx` intercepts HTTP and serves fixtures. No network in CI tier.

**Tier 2 — Seed regression (live, the 13-citation table + edge-case fixtures):**

```
tests/test_seed_citations.py
tests/test_seed_lint.py
tests/test_edge_publication_types.py   # retraction / corrigendum / preprint / EoC
```

Parametrized test per row of the seed table from the original prompt. Each:
1. Invokes `verify("<input form>")` with the citation as the user supplied it (Author-Year label, not PMID).
2. Asserts: `status == "verified"`, `pmid == expected`, `doi == expected`, `source_of_truth == expected`, `confidence == "high"`.
3. **Wong/Siah/Lo special case:** asserts PMID resolves to `29394327` (original) not `30445524` (corrigendum), even though PubMed ranks corrigendum higher. Asserts `canonical.publication_type` does NOT contain `"Corrigendum"`.

`test_edge_publication_types.py` adds mandatory live-tier fixtures Codex flagged as missing:
- **Known retracted PMID** — e.g., PMID 16642001 (Wakefield 1998 Lancet, retracted). Assert `canonical.publication_type` contains `"Retracted Publication"`, `warnings` lists retraction PMID + DOI.
- **Known corrigendum chain** — PMID 30445524 (Wong corrigendum). Assert default behavior swaps to original PMID 29394327; `--prefer-corrigendum` returns the corrigendum verbatim.
- **Known preprint DOI** — `10.1101/2020.03.30.20048819` (medRxiv COVID-19 preprint). Assert `canonical.publication_type` contains `"Preprint"`, `source_of_truth == "crossref"`.
- **Known expression-of-concern** — e.g., a PMID with `ExpressionOfConcernIn` field. Assert publication_type contains `"Expression Of Concern"`, warning surfaces notice PMID.

Runs against live APIs. Triggered by `pytest --live`. Skipped in CI.

`test_seed_lint.py` runs the FDA RFI paragraph verbatim through `lint_file()`, asserts zero violations after citations get enriched.

**Tier 3 — Integration smoke (live, cross-skill):**

```
tests/test_integration_lit_search.py
tests/test_integration_paper_edit.py
```

Imports actual skill scripts, runs against tiny fixtures, asserts they correctly call `verify_batch()` and reflect results.

**Coverage gate:** `pytest --cov=citation_verify --cov-fail-under=85`. Branches in `verifier.py` get full coverage.

**Eval suite (separate from tests, lives in `evals/`):**

```
evals/seed_citations.json    # 13 + ~30 more hand-curated cases across edge categories
evals/run_eval.py            # walks JSON, reports {success rate, per-status breakdown, regression diff}
evals/baseline.json          # snapshot of last-known-good results
```

Run before any source-module change to detect match-rate regressions.

**Test data hygiene:**
- Fixtures never include real API keys (`ncbi_api_key: "TEST_KEY"`).
- Fixtures regenerated annually via `scripts/refresh_fixtures.py`.

## Seed Regression Citations

Verified test cases from the brainstorming seed prompt. Validator must reproduce these exact PMID/DOI/source mappings.

| Label | PMID | DOI | Expected source_of_truth |
|---|---|---|---|
| IOM 2010 *Transforming Clinical Research in the US* | — | 10.17226/12900 | nap |
| NASEM 2022 *Envisioning a Transformed Clinical Trials Enterprise for 2030* | — | 10.17226/26349 | nap |
| ASCO 2025 Special Report (Balogh, Levit, Unger et al.) | 41052457 | 10.1200/op-25-00233 | crossref |
| NCCN Guidelines | — | — | doi_org (status: inferred) |
| IOM 2013 *Implementing a National Cancer Clinical Trials System for the 21st Century* | — | — | bookshelf (NBK202108) |
| Unger 2024 JCO | 38564681 | 10.1200/JCO.23.01030 | pubmed |
| Unger 2021 JNCI | 33022716 | 10.1093/jnci/djaa155 | pubmed |
| Unger 2019 JNCI | 30856272 | 10.1093/jnci/djy221 | pubmed |
| Snyder 2022 JCO | 35427183 | 10.1200/JCO.22.00537 | pubmed |
| Wong, Siah, Lo 2019 | 29394327 | 10.1093/biostatistics/kxx069 | pubmed (must prefer original over corrigendum PMID:30445524) |
| DiMasi 2016 | 26928437 | 10.1016/j.jhealeco.2016.01.012 | pubmed |
| Hay 2014 | 24406927 | 10.1038/nbt.2786 | pubmed |
| Kim 2021 CCR | 33563632 | 10.1158/1078-0432.CCR-20-3852 | pubmed |

## Gotchas Captured From Brainstorming + Codex Review

1. **PubMed `<doi>[doi]` search is unreliable** — `esearch?term=10.xxxx/yyy[doi]` returned zero hits for every seed citation despite all being real. Title-keyword fallback mandatory.
2. **Books and policy pages have no PMID** — IOM/NASEM books, NCCN guidelines, FDA guidance need NAP DOI resolver, NCBI Bookshelf NBK IDs, or direct URL HEAD.
3. **Corrigenda outrank originals** — PubMed search for Wong/Siah/Lo returned corrigendum PMID 30445524 at higher rank than original 29394327. Validator must prefer the original unless `--prefer-corrigendum`.
4. **Crossref fills PubMed gaps** — ASCO 2025 returned 16-author list and full container metadata from `api.crossref.org/works/{doi}` when PubMed hadn't indexed yet.
5. **Paywalled DOIs 403 on direct GET** — Crossref still works. Don't conclude DOI invalid from a 403.
6. **Title-based search needs author name + distinctive title fragment** — common-word queries fail.
7. **Multiple PMIDs per DOI** — articles with errata can share a DOI across original + correction. Rank by year descending, then drop publication_type ∈ {Corrigendum, Erratum, Comment, Letter}.
8. **Expression of Concern is its own PubMed status** — distinct from `Retracted Publication`. Validator surfaces it explicitly via `canonical.publication_type` and warnings.
9. **PubMed can return Bookshelf-linked records** — a PMID's `<Journal>` field can resolve to an NBK ID. Hand off mid-chain to bookshelf.py rather than format as journal article.
10. **Title-comparison needs Unicode normalization** — NFKD-normalize, lowercase, strip subtitle after first `:` or `—` before comparing query.title to canonical.title. Author comparison: last-name + first-initial only (full first names diverge across MEDLINE schema versions).
11. **SQLite WAL/SHM under iCloud** — file-provider extension evicts WAL/SHM independently of the main `.db`. Mitigated by leading-dot dir exclusion + `.nosync` fallback. Verified by setup script on first run.
12. **In-flight deduplication is mandatory for batches** — two coroutines cache-missing on the same key would both fire network requests without an `asyncio.Event` lock keyed on `cache_key`.
13. **Crossref polite pool needs a User-Agent with mailto:** — `citation-verify/<ver> (mailto:bianji@iu.edu)` gets the 50/s polite-pool rate vs ~5/s anonymous.

## Deliverables Checklist

- [ ] `SKILL.md` with triggers + usage + invocation examples
- [ ] `citation_verify/` Python package implementing verification chain
- [ ] `scripts/cite-verify` CLI wrapper
- [ ] Unit test suite (Tier 1) at ≥85% coverage
- [ ] Seed regression suite (Tier 2) with all 13 citations passing
- [ ] Eval suite (`evals/`) with baseline snapshot
- [ ] `tools/lint_vault_sections.py --check citations` integration
- [ ] CLAUDE.md + AGENTS.md hard-rule block inserted
- [ ] Memory entry `feedback_citation_verification_mandatory.md`
- [ ] DESIGN.md (this file) committed
- [ ] Documentation of fallback behavior + integration patterns for `/lit-search`, `/lit-extract`, `/paper-edit`, `/proposal-edit`
