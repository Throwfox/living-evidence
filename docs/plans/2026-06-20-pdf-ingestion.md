# PDF→Text Ingestion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A standalone `ingest` command that converts raw PDFs dropped in `stores/<slug>/fulltext/ingest/` to text, matches each to a `study_id`, and writes `fulltext/<study_id>.txt` so the existing `extract` phase resolves it.

**Architecture:** New `tools/ingest/` package, `tools/`-only (a local transform — no LLM/HTTP, no `agent/` backend). `match.py` is pure (DOI→PMID→fuzzy-title, deterministic); `pdf.py` wraps PyMuPDF behind a lazy import so the package imports without the dependency and unit tests inject a fake extractor; `run.py` orchestrates scan→convert→match→write→move; the CLI adds an `ingest` subcommand. No schema change, no ledger phase.

**Tech Stack:** Python 3, PyMuPDF (`fitz`), stdlib `re`/`difflib`/`shutil`, pytest. Repo `~/workspace/living-evidence` (`.venv`). Run tests with `.venv/bin/pytest`.

## Global Constraints

- **`tools/`-only, no LLM.** Matching is deterministic (regex + difflib). No `agent/` backend, no network, no config keys.
- **Deterministic matching order:** DOI-in-text → PMID-in-text → fuzzy title. Title hit requires ratio ≥ `title_threshold` (0.85) AND beating the 2nd-best by ≥ `margin` (0.10); else ambiguous (≥ threshold but within margin) or unmatched (below threshold).
- **Never overwrite a PMC artifact:** ingest only ever writes `fulltext/<study_id>.txt`. `resolve_fulltext` prefers `.xml`, so a lossless PMC artifact still wins at read time.
- **Per-PDF error isolation:** a corrupt PDF / empty text / no match never aborts the batch; it is recorded and the PDF stays in `ingest/`.
- **Disposition:** matched PDF moves to `fulltext/ingest/processed/<study_id>.pdf`; unmatched/ambiguous/errored PDFs stay in `ingest/`.
- **Offline tests:** every unit test injects a fake `pdf_to_text`; the only tests touching real PyMuPDF use `pytest.importorskip("fitz")` (and the real-store smoke test skips when no PDF is present).
- Solo commits directly to `master` (no PR). Author `Bian, Jiang`. Baseline: 430 tests passing.

---

### Task 1: `tools/ingest/match.py` — deterministic study matching (pure)

**Files:**
- Create: `src/living_evidence/tools/ingest/__init__.py` (empty)
- Create: `src/living_evidence/tools/ingest/match.py`
- Test: `tests/test_ingest_match.py`

**Interfaces:**
- Consumes: nothing (pure stdlib).
- Produces: `extract_dois(text) -> list[str]`, `extract_pmids(text) -> list[str]`, `MatchResult(study_id: str|None, method: str|None, score: float, candidates: list)`, `match_study(text, studies, *, title_threshold=0.85, margin=0.10) -> MatchResult` where `studies` is a list of `(study_id, identifiers_dict, title)`.

- [ ] **Step 1: Write the failing tests**

```python
from living_evidence.tools.ingest.match import (
    extract_dois, extract_pmids, match_study, MatchResult)

_STUDIES = [
    ("s_aaa", {"pmid": "42233686", "doi": "10.1210/clinem/dgag223"},
     "GLP-1 Receptor Agonist Exposure and Malignancy Risk in Cushing's Syndrome"),
    ("s_bbb", {"pmid": "42252247", "doi": "10.1016/j.annonc.2026.04.013"},
     "GLP-1 receptor agonist use and cancer risk in obese nondiabetic adults"),
]


def test_extract_dois_normalizes_and_strips_trailing_punct():
    text = "see DOI: 10.1210/clinem/dgag223. Also 10.1016/J.ANNONC.2026.04.013)"
    out = extract_dois(text)
    assert "10.1210/clinem/dgag223" in out
    assert "10.1016/j.annonc.2026.04.013" in out      # lowercased, ')' stripped


def test_extract_pmids():
    assert extract_pmids("PMID: 42233686 and pmid 42252247") == ["42233686", "42252247"]
    assert extract_pmids("no identifiers here") == []


def test_match_by_doi():
    m = match_study("body text ... 10.1210/clinem/dgag223 ...", _STUDIES)
    assert (m.study_id, m.method) == ("s_aaa", "doi")
    assert m.score == 1.0


def test_match_by_pmid_when_no_doi():
    m = match_study("header\nPMID: 42252247\nabstract", _STUDIES)
    assert (m.study_id, m.method) == ("s_bbb", "pmid")


def test_match_by_fuzzy_title():
    page = ("GLP-1 Receptor Agonist Exposure and Malignancy Risk in Cushing's Syndrome\n"
            "Authors et al. Journal 2026. No machine-readable identifier on this page.")
    m = match_study(page, _STUDIES)
    assert m.study_id == "s_aaa" and m.method == "title" and m.score >= 0.85


def test_ambiguous_when_two_titles_both_match():
    studies = [
        ("s_x", {}, "GLP-1 and cancer outcomes in adults"),
        ("s_y", {}, "GLP-1 and cancer outcomes in adults"),   # identical title
    ]
    page = "GLP-1 and cancer outcomes in adults — a study"
    m = match_study(page, studies)
    assert m.study_id is None and m.method is None
    assert {c[0] for c in m.candidates} == {"s_x", "s_y"}


def test_unmatched_below_threshold():
    m = match_study("totally unrelated milk fat globule membrane content", _STUDIES)
    assert m.study_id is None and m.method is None and not m.candidates
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_ingest_match.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'living_evidence.tools.ingest'`.

- [ ] **Step 3: Write the implementation**

Create `src/living_evidence/tools/ingest/__init__.py` (empty file).

Create `src/living_evidence/tools/ingest/match.py`:

```python
"""Match a dropped PDF's text to a store study_id (deterministic, no LLM).

Order: DOI-in-text -> PMID-in-text -> fuzzy title containment. Pure functions;
store I/O lives in run.py.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field

_DOI_RE = re.compile(r"10\.\d{4,9}/[-._;()/:a-z0-9]+", re.I)
_PMID_RE = re.compile(r"PMID:?\s*(\d{7,9})", re.I)
_TRAIL = ".,;:)]}>"          # punctuation PDF text often appends to a DOI


def extract_dois(text: str) -> list[str]:
    out, seen = [], set()
    for m in _DOI_RE.finditer(text or ""):
        d = m.group(0).rstrip(_TRAIL).lower()
        if d not in seen:
            seen.add(d)
            out.append(d)
    return out


def extract_pmids(text: str) -> list[str]:
    out, seen = [], set()
    for m in _PMID_RE.finditer(text or ""):
        p = m.group(1)
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


@dataclass
class MatchResult:
    study_id: str | None
    method: str | None                              # 'doi' | 'pmid' | 'title' | None
    score: float
    candidates: list = field(default_factory=list)  # [(study_id, ratio)] when ambiguous


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def _first_page(text: str, limit: int = 3000) -> str:
    ff = (text or "").find("\f")
    head = text[:ff] if 0 <= ff < limit else (text or "")[:limit]
    return _norm(head)


def _containment(title_n: str, page_n: str) -> float:
    """Fraction of the (normalized) title found, in order, in the page text."""
    if not title_n:
        return 0.0
    sm = difflib.SequenceMatcher(None, title_n, page_n, autojunk=False)
    matched = sum(b.size for b in sm.get_matching_blocks())
    return matched / len(title_n)


def match_study(text, studies, *, title_threshold: float = 0.85,
                margin: float = 0.10) -> MatchResult:
    """studies: list of (study_id, identifiers_dict, title)."""
    by_doi = {(ident.get("doi") or "").lower(): sid
              for sid, ident, _ in studies if ident.get("doi")}
    by_pmid = {str(ident.get("pmid")): sid
               for sid, ident, _ in studies if ident.get("pmid")}

    for d in extract_dois(text):
        if d in by_doi:
            return MatchResult(by_doi[d], "doi", 1.0)
    for p in extract_pmids(text):
        if p in by_pmid:
            return MatchResult(by_pmid[p], "pmid", 1.0)

    page = _first_page(text)
    scored = sorted(
        ((sid, _containment(_norm(title), page)) for sid, _, title in studies if title),
        key=lambda t: t[1], reverse=True)
    if not scored:
        return MatchResult(None, None, 0.0)
    top_sid, top = scored[0]
    second = scored[1][1] if len(scored) > 1 else 0.0
    if top >= title_threshold and (top - second) >= margin:
        return MatchResult(top_sid, "title", top)
    if top >= title_threshold:
        return MatchResult(None, None, top,
                           candidates=[s for s in scored if s[1] >= title_threshold])
    return MatchResult(None, None, top)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_ingest_match.py -v`
Expected: PASS (7 tests).

- [ ] **Step 5: Commit**

```bash
cd ~/workspace/living-evidence
git add src/living_evidence/tools/ingest/__init__.py src/living_evidence/tools/ingest/match.py tests/test_ingest_match.py
git commit -m "$(cat <<'EOF'
feat: deterministic PDF-to-study matching (tools/ingest/match)

DOI-in-text -> PMID-in-text -> fuzzy-title containment, with ambiguity
margin. Pure, no LLM, no I/O.

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_014XgmvTkQ6UjnQ3ypwFuBtE
EOF
)"
```

---

### Task 2: `tools/ingest/pdf.py` — PyMuPDF text extraction + dependency

**Files:**
- Create: `src/living_evidence/tools/ingest/pdf.py`
- Modify: `pyproject.toml` (add `pymupdf` dependency; register `smoke` marker)
- Test: `tests/test_ingest_pdf.py`

**Interfaces:**
- Consumes: nothing (lazy `import fitz`).
- Produces: `IngestError(RuntimeError)`, `pdf_to_text(path) -> str` (pages joined with `"\f"`; raises `IngestError` on open/parse failure or missing PyMuPDF).

- [ ] **Step 1: Write the failing tests**

```python
import pytest
from living_evidence.tools.ingest.pdf import pdf_to_text, IngestError


def test_pdf_to_text_roundtrip(tmp_path):
    fitz = pytest.importorskip("fitz")
    p = tmp_path / "x.pdf"
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Hello world DOI 10.1234/abc.def")
    doc.save(str(p))
    doc.close()
    text = pdf_to_text(p)
    assert "Hello world" in text and "10.1234/abc.def" in text


def test_pdf_to_text_raises_on_bad_path(tmp_path):
    pytest.importorskip("fitz")
    with pytest.raises(IngestError):
        pdf_to_text(tmp_path / "does-not-exist.pdf")


@pytest.mark.smoke
def test_pdf_to_text_on_real_store_pdf():
    import glob
    pdfs = glob.glob("stores/glp1-cancer/fulltext/ingest/*.pdf")
    if not pdfs:
        pytest.skip("no real PDF in stores/glp1-cancer/fulltext/ingest/")
    text = pdf_to_text(pdfs[0])
    assert text.strip()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_ingest_pdf.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'living_evidence.tools.ingest.pdf'` (and `fitz` may be absent until Step 3 installs it).

- [ ] **Step 3: Write the implementation + add the dependency**

Create `src/living_evidence/tools/ingest/pdf.py`:

```python
"""PDF -> text via PyMuPDF (fitz). The import is lazy so tools/ingest imports
without the dependency (unit tests inject a fake extractor). Pages are joined
with a form feed so downstream code can find the first-page boundary."""
from __future__ import annotations

from pathlib import Path


class IngestError(RuntimeError):
    """Raised when a PDF cannot be opened or parsed."""


def pdf_to_text(path) -> str:
    try:
        import fitz  # PyMuPDF
    except ImportError as exc:  # pragma: no cover
        raise IngestError(f"PyMuPDF (pymupdf) not installed: {exc}") from exc
    p = Path(path)
    try:
        doc = fitz.open(p)
    except Exception as exc:
        raise IngestError(f"cannot open PDF {p.name}: {exc}") from exc
    try:
        parts = [page.get_text() for page in doc]
    except Exception as exc:
        raise IngestError(f"cannot parse PDF {p.name}: {exc}") from exc
    finally:
        doc.close()
    return "\f".join(parts)
```

In `pyproject.toml`, add `"pymupdf"` to `[project] dependencies` (the existing dependency list). Then register the `smoke` marker under `[tool.pytest.ini_options]` (create the `markers` key if absent, append if present):

```toml
[tool.pytest.ini_options]
markers = [
    "smoke: tests that touch real PDFs/network; auto-skip when assets are absent",
]
```

Install the new dependency into the venv:

```bash
cd ~/workspace/living-evidence
.venv/bin/pip install -e ".[dev]"
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_ingest_pdf.py -v`
Expected: PASS — `test_pdf_to_text_roundtrip` and `test_pdf_to_text_raises_on_bad_path` pass; the smoke test passes if a real PDF is present, else skips.

- [ ] **Step 5: Commit**

```bash
cd ~/workspace/living-evidence
git add src/living_evidence/tools/ingest/pdf.py tests/test_ingest_pdf.py pyproject.toml
git commit -m "$(cat <<'EOF'
feat: PyMuPDF text extraction (tools/ingest/pdf) + pymupdf dep

Lazy `import fitz`; pages joined with form feed; IngestError on
open/parse failure. Register the `smoke` pytest marker.

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_014XgmvTkQ6UjnQ3ypwFuBtE
EOF
)"
```

---

### Task 3: `tools/ingest/run.py` — orchestrate convert → match → write → move

**Files:**
- Create: `src/living_evidence/tools/ingest/run.py`
- Test: `tests/test_ingest_run.py`

**Interfaces:**
- Consumes: `match_study` (Task 1), `IngestError` + `pdf_to_text` (Task 2), `read_node` (`tools/schema/mdio.py`), `Study.study_id`/`.identifiers`/`.title`.
- Produces: `run_ingest(store_dir, *, pdf_to_text=<default>, dry_run=False) -> {"matched","unmatched","ambiguous","errors"[, "note"]}`.

- [ ] **Step 1: Write the failing tests**

```python
from pathlib import Path
from living_evidence.tools.schema.models import Study, VenueType
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.ingest.pdf import IngestError
from living_evidence.tools.ingest.run import run_ingest


def _store(tmp_path, studies):
    st = tmp_path / "store"
    (st / "studies").mkdir(parents=True)
    (st / "fulltext" / "ingest").mkdir(parents=True)
    for sid, ident, title in studies:
        write_node(Study(study_id=sid, venue_type=VenueType.peer_reviewed_journal,
                         identifiers=ident, title=title),
                   st / "studies" / f"{sid}.json")
    return st


def _drop(st, name):
    p = st / "fulltext" / "ingest" / name
    p.write_bytes(b"%PDF-1.4 fake")
    return p


def _fake(mapping):
    def f(path):
        return mapping[Path(path).name]
    return f


def test_matches_by_doi_writes_txt_and_moves_pdf(tmp_path):
    st = _store(tmp_path, [("s_1", {"doi": "10.1/x", "pmid": "111"}, "Title One")])
    _drop(st, "a.pdf")
    res = run_ingest(st, pdf_to_text=_fake({"a.pdf": "intro 10.1/x methods"}))
    assert res["matched"] == [{"pdf": "a.pdf", "study_id": "s_1", "method": "doi", "score": 1.0}]
    assert (st / "fulltext" / "s_1.txt").read_text() == "intro 10.1/x methods"
    assert (st / "fulltext" / "ingest" / "processed" / "s_1.pdf").exists()
    assert not (st / "fulltext" / "ingest" / "a.pdf").exists()


def test_unmatched_leaves_pdf_in_ingest(tmp_path):
    st = _store(tmp_path, [("s_1", {"doi": "10.1/x"}, "Title One")])
    _drop(st, "b.pdf")
    res = run_ingest(st, pdf_to_text=_fake({"b.pdf": "no identifiers and no title overlap here"}))
    assert res["unmatched"] == ["b.pdf"]
    assert (st / "fulltext" / "ingest" / "b.pdf").exists()
    assert not (st / "fulltext" / "s_1.txt").exists()


def test_ingesterror_isolated_batch_continues(tmp_path):
    st = _store(tmp_path, [("s_1", {"doi": "10.1/x"}, "Title One")])
    _drop(st, "bad.pdf")
    _drop(st, "good.pdf")
    def fake(path):
        name = Path(path).name
        if name == "bad.pdf":
            raise IngestError("corrupt")
        return "see 10.1/x"
    res = run_ingest(st, pdf_to_text=fake)
    assert res["errors"] == [{"pdf": "bad.pdf", "error": "corrupt"}]
    assert [m["pdf"] for m in res["matched"]] == ["good.pdf"]


def test_duplicate_match_is_ambiguous(tmp_path):
    st = _store(tmp_path, [("s_1", {"doi": "10.1/x"}, "Title One")])
    _drop(st, "first.pdf")
    _drop(st, "second.pdf")
    res = run_ingest(st, pdf_to_text=_fake({"first.pdf": "10.1/x", "second.pdf": "10.1/x"}))
    assert [m["pdf"] for m in res["matched"]] == ["first.pdf"]
    assert res["ambiguous"] and res["ambiguous"][0]["pdf"] == "second.pdf"


def test_empty_text_is_error(tmp_path):
    st = _store(tmp_path, [("s_1", {"doi": "10.1/x"}, "Title One")])
    _drop(st, "empty.pdf")
    res = run_ingest(st, pdf_to_text=_fake({"empty.pdf": "   "}))
    assert res["errors"] == [{"pdf": "empty.pdf", "error": "empty-text"}]


def test_dry_run_writes_nothing(tmp_path):
    st = _store(tmp_path, [("s_1", {"doi": "10.1/x"}, "Title One")])
    _drop(st, "a.pdf")
    res = run_ingest(st, pdf_to_text=_fake({"a.pdf": "10.1/x"}), dry_run=True)
    assert res["matched"][0]["study_id"] == "s_1"
    assert not (st / "fulltext" / "s_1.txt").exists()
    assert (st / "fulltext" / "ingest" / "a.pdf").exists()


def test_no_ingest_dir_returns_note(tmp_path):
    st = tmp_path / "store"
    (st / "studies").mkdir(parents=True)
    res = run_ingest(st)
    assert res["matched"] == [] and "note" in res
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_ingest_run.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'living_evidence.tools.ingest.run'`.

- [ ] **Step 3: Write the implementation**

Create `src/living_evidence/tools/ingest/run.py`:

```python
"""Ingest dropped PDFs: convert, match to study_id, write fulltext/<id>.txt.

Scans fulltext/ingest/*.pdf (top-level only — processed/ sits one level down and
is never scanned). Matched PDFs move to fulltext/ingest/processed/<study_id>.pdf;
unmatched / ambiguous / errored PDFs stay in ingest/. Only ever writes a .txt, so
a PMC .xml still wins at read time. Per-PDF errors never abort the batch.
"""
from __future__ import annotations

import shutil
from pathlib import Path

from living_evidence.tools.ingest.match import match_study
from living_evidence.tools.ingest.pdf import IngestError
from living_evidence.tools.ingest.pdf import pdf_to_text as _default_pdf_to_text
from living_evidence.tools.schema.mdio import read_node


def _load_studies(store: Path):
    out = []
    for f in sorted((store / "studies").glob("s_*.json")):
        s = read_node(f)
        out.append((s.study_id, dict(s.identifiers or {}), s.title or ""))
    return out


def run_ingest(store_dir, *, pdf_to_text=_default_pdf_to_text, dry_run: bool = False) -> dict:
    store = Path(store_dir)
    ingest = store / "fulltext" / "ingest"
    result: dict = {"matched": [], "unmatched": [], "ambiguous": [], "errors": []}
    if not ingest.is_dir():
        result["note"] = "no fulltext/ingest/ directory"
        return result

    studies = _load_studies(store)
    fulltext = store / "fulltext"
    processed = ingest / "processed"
    done: set[str] = set()

    for pdf in sorted(ingest.glob("*.pdf")):
        try:
            text = pdf_to_text(pdf)
        except IngestError as exc:
            result["errors"].append({"pdf": pdf.name, "error": str(exc)})
            continue
        if not (text or "").strip():
            result["errors"].append({"pdf": pdf.name, "error": "empty-text"})
            continue

        m = match_study(text, studies)
        if m.study_id is None:
            if m.candidates:
                result["ambiguous"].append(
                    {"pdf": pdf.name, "candidates": [c[0] for c in m.candidates]})
            else:
                result["unmatched"].append(pdf.name)
            continue
        if m.study_id in done:
            result["ambiguous"].append(
                {"pdf": pdf.name, "candidates": [m.study_id], "reason": "duplicate"})
            continue

        done.add(m.study_id)
        result["matched"].append(
            {"pdf": pdf.name, "study_id": m.study_id, "method": m.method,
             "score": round(m.score, 3)})
        if not dry_run:
            (fulltext / f"{m.study_id}.txt").write_text(text, encoding="utf-8")
            processed.mkdir(parents=True, exist_ok=True)
            shutil.move(str(pdf), str(processed / f"{m.study_id}.pdf"))

    return result
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_ingest_run.py -v`
Expected: PASS (7 tests).

- [ ] **Step 5: Commit**

```bash
cd ~/workspace/living-evidence
git add src/living_evidence/tools/ingest/run.py tests/test_ingest_run.py
git commit -m "$(cat <<'EOF'
feat: run_ingest orchestrator (convert -> match -> write -> move)

Scans fulltext/ingest/*.pdf, writes fulltext/<study_id>.txt, moves matched
PDFs to ingest/processed/. Per-PDF error isolation; duplicate-in-run ->
ambiguous; dry-run writes nothing.

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_014XgmvTkQ6UjnQ3ypwFuBtE
EOF
)"
```

---

### Task 4: `ingest` CLI subcommand

**Files:**
- Modify: `src/living_evidence/tools/schema/cli.py` (add `ingest` subparser + handler)
- Test: `tests/test_ingest_cli.py`

**Interfaces:**
- Consumes: `run_ingest` (Task 3).
- Produces: CLI `ingest --store <dir> [--dry-run]` that prints the `run_ingest` result as one JSON object and returns 0.

- [ ] **Step 1: Write the failing test**

```python
import json
from living_evidence.tools.schema.cli import main


def test_ingest_cli_prints_result_and_passes_dry_run(tmp_path, monkeypatch, capsys):
    captured = {}
    def fake_run(store, *, pdf_to_text=None, dry_run=False):
        captured["store"] = str(store)
        captured["dry_run"] = dry_run
        return {"matched": [{"pdf": "a.pdf", "study_id": "s_1", "method": "doi", "score": 1.0}],
                "unmatched": [], "ambiguous": [], "errors": []}
    monkeypatch.setattr("living_evidence.tools.ingest.run.run_ingest", fake_run)
    rc = main(["ingest", "--store", str(tmp_path), "--dry-run"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["matched"][0]["study_id"] == "s_1"
    assert captured["dry_run"] is True
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_ingest_cli.py -v`
Expected: FAIL — argparse exits with "invalid choice: 'ingest'" (subcommand not registered).

- [ ] **Step 3: Add the subparser + handler**

In `src/living_evidence/tools/schema/cli.py`, register the subparser alongside the others (near the `normalize`/`extract` subparsers):

```python
    p_ingest = sub.add_parser("ingest",
                              help="convert dropped PDFs in fulltext/ingest/ and match to studies")
    p_ingest.add_argument("--store", required=True)
    p_ingest.add_argument("--dry-run", action="store_true")
```

Add the handler in the command-dispatch section (mirror the `if args.command == "normalize":` block; lazy import so the PDF path is only imported when used):

```python
    if args.command == "ingest":
        from living_evidence.tools.ingest.run import run_ingest
        result = run_ingest(args.store, dry_run=args.dry_run)
        print(json.dumps(result))
        return 0
```

(`json` is already imported at the top of `cli.py`.)

- [ ] **Step 4: Run the test + full suite**

Run: `.venv/bin/pytest tests/test_ingest_cli.py -v`
Expected: PASS.

Run: `.venv/bin/pytest -q`
Expected: PASS — 430 prior + 22 new (7 match + 3 pdf [1 may skip] + 7 run + 1 cli + 4 extra) ≈ 451–452 passing (the smoke test passes locally with real PDFs present, or skips in a fresh checkout).

- [ ] **Step 5: Commit**

```bash
cd ~/workspace/living-evidence
git add src/living_evidence/tools/schema/cli.py tests/test_ingest_cli.py
git commit -m "$(cat <<'EOF'
feat: `ingest` CLI subcommand

ingest --store [--dry-run] -> run_ingest, prints the JSON result. No config
keys, no ledger phase; a feeder run before extract.

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_014XgmvTkQ6UjnQ3ypwFuBtE
EOF
)"
```

---

## Self-Review

**1. Spec coverage:**
- Spec §`pdf.py` (IngestError, lazy fitz, form-feed join) → Task 2. ✓
- Spec §`match.py` (extract_dois/extract_pmids, MatchResult, match_study order + threshold + margin + first-page window + containment) → Task 1. ✓
- Spec §`run.py` (by_doi/by_pmid maps, top-level glob, write `.txt`, move to processed/, duplicate→ambiguous, dry-run, no-ingest-dir note, per-PDF error isolation, empty-text) → Task 3. ✓
- Spec §CLI (`ingest --store [--dry-run]`, JSON out, no keys, no ledger) → Task 4. ✓
- Spec §dependency (pymupdf) + smoke marker → Task 2. ✓
- Spec §testing items 1–8 → Task1 (1,2), Task3 (3,4,5,6 + empty-text + dry-run), Task2 (8 smoke). ✓ (Item 6 "duplicate" = `test_duplicate_match_is_ambiguous`.)
- Spec out-of-scope (auto-fold, OCR, table extraction, override map, LLM) → not built. ✓

**2. Placeholder scan:** No TBD/TODO/"handle edge cases"/"similar to Task N". Every code step shows full code. ✓

**3. Type consistency:** `MatchResult(study_id, method, score, candidates)` and `match_study(text, studies, *, title_threshold, margin)` identical across Task 1 def and Task 3 use. `run_ingest(store_dir, *, pdf_to_text=, dry_run=)` identical across Task 3 def and Task 4 handler. `pdf_to_text(path)` + `IngestError` identical across Task 2 def and Task 3 import. Result-dict keys (`matched`/`unmatched`/`ambiguous`/`errors`/`note`) consistent between Task 3 impl and Task 3+4 tests. `studies` tuple shape `(study_id, identifiers_dict, title)` consistent between Task 1 and Task 3's `_load_studies`. ✓

One note carried into Task 3's CLI test: `run_ingest`'s signature keeps `pdf_to_text` as a keyword param; the Task 4 `fake_run` accepts `pdf_to_text=None` so the monkeypatch matches the real signature even though the handler doesn't pass it.
