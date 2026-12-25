"""The figure pictures inside a PDF full text.

A figure that a PDF holds as a picture (a raster image) has its printed numbers
nowhere in the PDF's text, so the extract step never sees them. `pdf_images`
finds those pictures, pairs each with its caption and renders it for the figure
readers. Line art drawn as vectors keeps its text in the PDF and is left alone.
A page that is one scanned picture is not a figure and is skipped.
"""
from __future__ import annotations

import re
from typing import Any

from living_evidence.tools.ingest.pdf import IngestError

_SPACES = re.compile(r"[     ]")
_CAPTION = re.compile(r"^\s*((?:fig(?:ure)?\.?|table)\s*\d+[a-z]?)(?![a-z0-9])[\s.:|\-–]*(.*)", re.I | re.S)
_MIN_SHARE = 0.04          # of the page: smaller pictures are logos and icons
_MIN_WIDTH, _MIN_HEIGHT = 120, 60          # points
_SCAN_SHARE, _SCAN_TEXT = 0.70, 400        # a page that is one picture with almost no text
_JOIN_GAP = 12             # points: panels of one figure sit this close together
_MARGIN = 4


def _merged(rects: list) -> list:
    """Pictures that touch or nearly touch are panels of one figure."""
    rects = list(rects)
    changed = True
    while changed:
        changed = False
        for i in range(len(rects)):
            for j in range(i + 1, len(rects)):
                a, b = rects[i], rects[j]
                near = (a.x0 - _JOIN_GAP <= b.x1 and b.x0 - _JOIN_GAP <= a.x1 and
                        a.y0 - _JOIN_GAP <= b.y1 and b.y0 - _JOIN_GAP <= a.y1)
                if near:
                    rects[i] = a | b
                    del rects[j]
                    changed = True
                    break
            if changed:
                break
    return rects


def _captions(page) -> list[tuple[Any, str, str]]:
    """(rectangle, label, caption text) of every text block that opens like a caption."""
    import fitz
    found = []
    for block in page.get_text("blocks"):
        if len(block) < 5 or not isinstance(block[4], str):
            continue
        text = " ".join(_SPACES.sub(" ", block[4]).split())
        match = _CAPTION.match(text)
        if match:
            label = " ".join(match.group(1).split())
            found.append((fitz.Rect(block[:4]), label[0].upper() + label[1:], match.group(2).strip()))
    return found


def pdf_images(pdf_bytes: bytes, *, render: bool = True, dpi: int = 200,
               max_pixels: int = 2600) -> list[dict[str, Any]]:
    """[{"kind", "label", "caption", "href", "page", "image", "media_type"}], in
    reading order. `href` names the picture within the file ("page6-image1").
    With render=False the pictures are located but not rendered ("image" is None)."""
    try:
        import fitz  # PyMuPDF
    except ImportError as exc:  # pragma: no cover
        raise IngestError(f"PyMuPDF (pymupdf) not installed: {exc}") from exc
    try:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception as exc:
        raise IngestError(f"cannot open PDF: {exc}") from exc
    out: list[dict[str, Any]] = []
    try:
        for number, page in enumerate(doc, 1):
            area = abs(page.rect)
            if not area:
                continue
            rects = []
            for info in page.get_image_info():
                rect = fitz.Rect(info["bbox"]) & page.rect
                if (abs(rect) >= _MIN_SHARE * area and rect.width >= _MIN_WIDTH
                        and rect.height >= _MIN_HEIGHT):
                    rects.append(rect)
            if not rects:
                continue
            if (any(abs(r) >= _SCAN_SHARE * area for r in rects)
                    and len(page.get_text().strip()) < _SCAN_TEXT):
                continue
            captions = _captions(page)
            taken: set[int] = set()
            ordered = sorted(_merged(rects), key=lambda r: (round(r.y0), round(r.x0)))
            for index, rect in enumerate(ordered, 1):
                # The caption is the nearest one under the picture, else the nearest above.
                best = None
                for k, (where, _label, _text) in enumerate(captions):
                    if k in taken:
                        continue
                    below = where.y0 >= rect.y1 - 6
                    gap = (where.y0 - rect.y1) if below else (rect.y0 - where.y1)
                    if gap < -6 or gap > 0.35 * page.rect.height:
                        continue
                    rank = (0 if below else 1, gap)
                    if best is None or rank < best[0]:
                        best = (rank, k)
                label, caption = f"Figure on page {number}", ""
                if best is not None:
                    taken.add(best[1])
                    _where, label, caption = captions[best[1]]
                image = None
                if render:
                    clip = fitz.Rect(rect.x0 - _MARGIN, rect.y0 - _MARGIN,
                                     rect.x1 + _MARGIN, rect.y1 + _MARGIN) & page.rect
                    scale = min(dpi / 72, max_pixels / max(clip.width, clip.height))
                    image = page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=clip,
                                            alpha=False).tobytes("png")
                out.append({"kind": "table" if label.lower().startswith("table") else "figure",
                            "label": label, "caption": caption[:1500],
                            "href": f"page{number}-image{index}", "page": number,
                            "image": image, "media_type": "image/png"})
    except IngestError:
        raise
    except Exception as exc:
        raise IngestError(f"cannot read the pictures of the PDF: {exc}") from exc
    finally:
        doc.close()
    return out
