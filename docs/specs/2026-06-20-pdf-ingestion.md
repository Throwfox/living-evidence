# PDF→Text Ingestion — Design

> **Status (2026-06-20):** Design approved. NOT yet implemented. Makes "drop the PDF" the primary full-text workflow for paywalled studies, feeding the existing `extract` phase.

**Goal:** Let a user drop raw PDFs (any filename) into `stores/<slug>/fulltext/ingest/`, then run one command that converts each PDF to text, matches it to the right `study_id`, and writes `fulltext/<study_id>.txt` — which `extract` already resolves. Today `resolve_fulltext` only finds `fulltext/<study_id>.{xml,txt,md}`, so the user must manually convert + rename each PDF to its opaque `study_id`. This removes that friction.

**Why now:** The live glp1-cancer run left 11 paywalled studies needing full text. The user downloaded all 11 PDFs but their filenames are heterogeneous (DOI tails like `dgag223.pdf`, Elsevier PIIs like `1-s2.0-S…-main.pdf`, title-named, author-named) and none match the `study_id` the pipeline needs. Manual convert+rename for every paywalled paper, every refresh, does not scale.

## Decisions (locked in discussion 2026-06-20)

1. **Matching = identifier-in-text, fuzzy-title fallback.** Extract the PDF text, regex for a DOI then PMID, match against each study's `identifiers`. No identifier hit → fuzzy-match the PDF's first-page text against study titles (difflib, high threshold + margin). Still no confident hit → leave in `ingest/`, report unmatched. Deterministic, no LLM.
2. **Library = PyMuPDF (`fitz`).** Best text/layout quality on dense clinical tables; AGPL accepted (private repo). Wheels bundle MuPDF (no system install).
3. **Trigger = standalone `ingest` command only.** Explicit two-step: `ingest` then `extract`. Not auto-folded into extract/refresh.
4. **Disposition = move matched PDF to `ingest/processed/<study_id>.pdf`.** Provenance kept + re-convertible; unmatched PDFs stay in `ingest/` for another pass; re-runs only reprocess what is still pending.

## Architecture & components

New **`tools/ingest/`** package (`tools/` layer — a local transform, no LLM/HTTP → no `agent/` backend).

### `tools/ingest/pdf.py`
```python
class IngestError(RuntimeError): ...
def pdf_to_text(path: Path) -> str:
    """Extract concatenated page text from a PDF via PyMuPDF. Raise IngestError
    on open/parse failure."""
```
- `import fitz` (PyMuPDF) done lazily inside the function so the rest of `tools/ingest` imports without the dependency (keeps unit tests that inject a fake extractor free of PyMuPDF).

### `tools/ingest/match.py` (pure, no I/O)
```python
_DOI_RE  = re.compile(r"10\.\d{4,9}/[-._;()/:a-z0-9]+", re.I)
_PMID_RE = re.compile(r"PMID:?\s*(\d{7,9})", re.I)

def extract_dois(text: str) -> list[str]:   # normalized lowercase, trailing punctuation stripped
def extract_pmids(text: str) -> list[str]:

@dataclass
class MatchResult:
    study_id: str | None
    method: str | None        # 'doi' | 'pmid' | 'title' | None
    score: float              # 1.0 for id hits; difflib ratio for title
    candidates: list[tuple[str, float]]   # for ambiguous reporting

def match_study(text: str, studies, *, title_threshold: float = 0.85,
                margin: float = 0.10) -> MatchResult:
    """studies: list of (study_id, identifiers_dict, title). Order: DOI → PMID →
    fuzzy title. Title hit requires top ratio >= title_threshold AND beats 2nd-best
    by >= margin; otherwise ambiguous (study_id=None, method=None, candidates set)
    or unmatched (below threshold)."""
```
- DOI normalization: lowercase, strip a trailing run of `.,;)]` (PDF text often appends punctuation to a DOI).
- Title fuzzy: normalize both sides (lowercase, collapse whitespace); compare the study title against the best-aligned window of the PDF's first-page text using `difflib.SequenceMatcher(None, title, window).ratio()`. First-page text = the portion of `text` up to the first form-feed / first ~3000 chars.

### `tools/ingest/run.py`
```python
def run_ingest(store_dir, *, pdf_to_text=pdf_to_text, dry_run: bool = False) -> dict:
    """Convert + match every fulltext/ingest/*.pdf; write fulltext/<study_id>.txt
    and move matched PDFs to fulltext/ingest/processed/<study_id>.pdf. Returns
    {matched, unmatched, ambiguous, errors}."""
```
- Builds `by_doi = {doi.lower(): study_id}` and `by_pmid = {pmid: study_id}` once from `studies/*.json` (accepted studies are the only extractable ones). Also keeps `(study_id, identifiers, title)` list for the fuzzy path.
- Scans **only** `fulltext/ingest/*.pdf` (top-level glob; `processed/` one level down is never scanned). Non-`.pdf` entries skipped silently.
- Per PDF: `pdf_to_text` → `match_study`. Confident match → write `fulltext/<study_id>.txt` (overwrite allowed; only ever writes `.txt`, so a PMC `.xml` still wins at read time) and move the PDF to `processed/<study_id>.pdf`. A second PDF matching an already-processed study this run → recorded as `ambiguous` (duplicate), not written.
- `dry_run` does everything except write/move.

### CLI (`tools/schema/cli.py`)
- `ingest --store <dir> [--dry-run]` → builds nothing from config (no keys needed; pure-local), calls `run_ingest`, prints the one-line JSON result. New subparser; no ledger phase.

### Dependency
- Add `pymupdf` to `pyproject.toml` `[project.dependencies]`.

## Data flow (per PDF, ordered)

1. `text = pdf_to_text(pdf)`. `IngestError` → `errors`, leave PDF, continue.
2. Empty `text` → `errors` (reason `empty-text`), leave PDF, continue.
3. DOI: first `extract_dois(text)` in `by_doi` → match (`doi`, 1.0).
4. PMID: else first `extract_pmids(text)` in `by_pmid` → match (`pmid`, 1.0).
5. Fuzzy title: else best study by ratio; ≥ threshold AND margin → match (`title`, ratio); ≥ threshold but within margin of 2nd → ambiguous; else unmatched.
6. Confident match → write `.txt` + move to `processed/`. Else PDF stays in `ingest/`.

Result: `{matched:[{pdf, study_id, method, score}], unmatched:[pdf], ambiguous:[{pdf, candidates}], errors:[{pdf, error}]}`.

## Error handling (all per-PDF; the batch never aborts)
- Corrupt/encrypted PDF → `IngestError` → `errors`, PDF stays.
- Empty extracted text → `errors` (`empty-text`), PDF stays.
- No write/move on any non-confident outcome — unmatched/ambiguous PDFs stay for a human to rename or map manually.
- `ingest/` missing → `{matched:[],unmatched:[],ambiguous:[],errors:[]}` with a `note`, not an error.

## Testing (TDD, offline — inject a fake `pdf_to_text`; no real PyMuPDF in unit tests)
1. `extract_dois` / `extract_pmids`: find ids in messy text; strip trailing punctuation; ignore non-matches; case-insensitive.
2. `match_study`: DOI hit; PMID hit when no DOI present; fuzzy-title hit ≥ threshold; ambiguous when top-2 within margin; unmatched below threshold.
3. `run_ingest` happy path: fake extractor returns text containing a known DOI → writes `fulltext/<study_id>.txt` with the text, moves PDF to `processed/<study_id>.pdf`, result `matched` has the right `{study_id, method:'doi'}`.
4. `run_ingest` unmatched: fake text with no known id/title → PDF stays in `ingest/`, listed in `unmatched`, no `.txt` written.
5. `run_ingest` error isolation: fake raises `IngestError` for one PDF → it lands in `errors`, the next PDF still processes.
6. `run_ingest` duplicate: two PDFs match the same study → first written, second `ambiguous`.
7. `--dry-run`: reports matches but writes/moves nothing (assert no files created/moved).
8. Real-PDF smoke (marked `@pytest.mark.smoke`, excluded from the default offline run): convert one actual `stores/glp1-cancer/fulltext/ingest/*.pdf` via PyMuPDF and assert non-empty text.

## Out of scope
- Auto-running ingest inside `extract`/`refresh` (decision 3: explicit standalone command).
- Table-aware PDF extraction (PyMuPDF plain text is enough; the extractor tolerates messy text and GRADE tables are usually restated in prose).
- OCR for scanned PDFs (no text layer → `empty-text` error; user handles those manually).
- A manual `study_id`-override map for stubborn unmatched PDFs (revisit only if the fuzzy fallback proves insufficient in practice).
- LLM-assisted matching (rejected: non-deterministic on a provenance-critical step).

## Reused interfaces
`resolve_fulltext` / `_local_fulltext` (`tools/pipeline/extract_run.py`, `_FULLTEXT_EXTS=(".xml",".txt",".md")` — already reads `fulltext/<study_id>.txt`); `read_node` (`tools/schema/mdio.py`) to load studies; `Study.identifiers` (`{pmid, doi}` dict) + `Study.title`; CLI subparser pattern (`tools/schema/cli.py`). No schema change; no ledger phase.
