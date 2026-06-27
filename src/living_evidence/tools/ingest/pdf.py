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
