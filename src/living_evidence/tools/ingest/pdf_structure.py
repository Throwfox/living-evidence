"""A PDF as the text form the pipeline gives an XML paper: headings and table rows.

Plain PDF text (`pdf_to_text`) has no headings and prints every table cell on a
line of its own. A table row then does not exist as one piece of text, so the
extractor has to guess which number belongs to which row and the verifier
cannot find the row a claim quotes. On two dev papers (December 2026) every
gold estimate was extracted from the plain text, but 5 of 16 table estimates
of one paper failed verification for that reason; with rows rebuilt, none did.

The rows and headings come from pymupdf4llm (its layout parser, its OCR off),
page by page. It is not faithful on every page: it can drop characters in a
table (a page that printed "0.0266" came out as "00266"). So each page is
checked against the PDF's own text layer, and a page that lost a decimal
number, or most of its words, is kept as plain text, as before. On 44 PDFs
(507 pages) 4% of the pages were kept plain, 1 of the 70 that print an
interval.

Without pymupdf4llm, or if it fails, there is no structured text and the
caller uses the plain text.
"""
from __future__ import annotations

import re
from typing import Any

STRUCTURE_VERSION = "pdf-structure-v1"

# Text that is on the page but not part of the paper: a publisher's layout
# marks, links and DOIs (their digits look like decimal numbers), download stamps.
_NOISE = re.compile(r"\[BB:[^\]]*\]|https?://\S+|\b10\.\d{4,9}/\S+|(?i:downloaded from)[^\n]*")
_DECIMAL = re.compile(r"(?<![\d.])\d+\.\d+(?![\d])")
_WORD = re.compile(r"[a-z]{5,}")
_MIN_WORDS_KEPT = 0.5


def _strip_markup(text: str) -> str:
    text = re.sub(r"<br\s*/?>", " ", text)
    text = re.sub(r"</?(?:sup|sub|u)>", "", text)
    text = text.replace("**", "")
    text = re.sub(r"(?<!\w)_([^_\n]+)_(?!\w)", r"\1", text)
    return re.sub(r"[ \t]+", " ", text).strip()


def _table_cells(line: str) -> list[str]:
    """The cells of one Markdown table line; empty cells are kept, so a row
    with no label still starts with an empty cell."""
    line = line.strip()
    inner = line[1:-1] if line.endswith("|") and len(line) > 1 else line[1:]
    return [_strip_markup(cell) for cell in inner.split("|")]


def markdown_to_pipeline_text(markdown: str) -> str:
    """Markdown from the converter -> "## Heading" blocks, paragraphs, and table
    blocks of the form the chunker recognises: "Table N", the caption, then one
    row a line with " | " between cells. A table without a caption above it
    starts with the word "Table"."""
    blocks: list[tuple[str, str]] = []
    paragraph: list[str] = []
    table: list[list[str]] = []

    def close_paragraph() -> None:
        if not paragraph:
            return
        text = "\n".join(paragraph)
        if text.lstrip().startswith("#"):
            heading = _strip_markup(text.lstrip("# ").replace("\n", " "))
            if heading:
                blocks.append(("heading", "## " + heading))
        else:
            body = "\n".join(_strip_markup(re.sub(r"^\s*>\s?", "", line)) for line in paragraph)
            if body.strip():
                blocks.append(("paragraph", body))
        paragraph.clear()

    def close_table() -> None:
        if not table:
            return
        head = "Table"
        if blocks and blocks[-1][0] == "paragraph":
            caption = re.match(r"(?is)\s*(table\s*\d+)[\s.:|]*(.*)", blocks[-1][1])
            if caption:
                blocks.pop()
                rest = " ".join(caption.group(2).split())
                head = caption.group(1).strip() + ("\n" + rest if rest else "")
        blocks.append(("table", head + "\n" + "\n".join(" | ".join(cells) for cells in table)))
        table.clear()

    for line in markdown.split("\n"):
        if line.startswith("|"):
            close_paragraph()
            if not re.fullmatch(r"\|[\s:\-|]+", line.strip()):
                table.append(_table_cells(line))
            continue
        close_table()
        if not line.strip():
            close_paragraph()
        elif line.lstrip().startswith("#"):
            close_paragraph()
            paragraph.append(line)
            close_paragraph()
        else:
            paragraph.append(line)
    close_paragraph()
    close_table()
    return "\n\n".join(text for _kind, text in blocks)


def page_is_faithful(plain_page: str, converted_page: str) -> bool:
    """True when the converted page kept every decimal number the PDF's text
    layer prints on that page, and at least half of its longer words."""
    plain = _NOISE.sub(" ", plain_page)
    if not set(_DECIMAL.findall(plain)) <= set(_DECIMAL.findall(converted_page)):
        return False
    wanted = set(_WORD.findall(plain.lower()))
    if not wanted:
        return True
    kept = wanted & set(_WORD.findall(converted_page.lower()))
    return len(kept) >= _MIN_WORDS_KEPT * len(wanted)


def pdf_structured_text(raw: bytes) -> tuple[str, dict[str, Any]] | None:
    """(text, what was done) for a PDF, or None when no structured text can be
    made. Pages are separated by a blank line; a page that fails
    `page_is_faithful` is the PDF's plain text for that page."""
    try:
        import fitz  # PyMuPDF
        import pymupdf4llm
        from pymupdf4llm.helpers.document_layout import OCRMode
    except Exception:  # noqa: BLE001 - the converter is optional
        return None
    try:
        doc = fitz.open(stream=raw, filetype="pdf")
    except Exception:  # noqa: BLE001
        return None
    try:
        plain_pages = [page.get_text() for page in doc]
        # Its OCR stays off: numbers read from a picture are the figure-reading
        # step's job, where two models must agree before a number is kept.
        chunks = pymupdf4llm.to_markdown(doc, show_progress=False, use_ocr=OCRMode.NEVER,
                                         page_chunks=True)
    except Exception:  # noqa: BLE001 - any converter failure means "use the plain text"
        return None
    finally:
        doc.close()
    if not isinstance(chunks, list) or len(chunks) != len(plain_pages):
        return None
    pages: list[str] = []
    kept_plain: list[int] = []
    for number, (plain, chunk) in enumerate(zip(plain_pages, chunks), 1):
        converted = markdown_to_pipeline_text(chunk.get("text") or "") if isinstance(chunk, dict) else ""
        if converted.strip() and page_is_faithful(plain, converted):
            pages.append(converted)
        else:
            kept_plain.append(number)
            if plain.strip():
                pages.append(plain.strip())
    text = "\n\n".join(pages).strip()
    if not text:
        return None
    return text + "\n", {"version": STRUCTURE_VERSION, "pages": len(plain_pages),
                         "pages_kept_as_plain_text": kept_plain,
                         "converter": f"pymupdf4llm {getattr(pymupdf4llm, '__version__', 'unknown')}"}
