"""Parse Markdown documents for inline citations + references section."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from citation_verify.models import CitationQuery
from citation_verify.parsers.string_parser import parse_citation_string
from citation_verify.parsers.identifier import extract_all

INLINE_WITH_ID_RE = re.compile(
    r"\[(?P<label>[^\]]+?)\s*\((?P<scheme>PMID|DOI|URL|NBK):\s*(?P<id>[^)]+)\)\]",
    re.IGNORECASE,
)
INLINE_LABEL_RE = re.compile(
    r"\[(?P<label>[A-Z][\w\s&\-\.,]+\s\d{4}[^\]]*?)\]"
)
NUMERIC_WITH_ID_RE = re.compile(
    r"\[(?P<num>\d+)\]\s*\((?P<scheme>PMID|DOI|URL|NBK):\s*(?P<id>[^)]+)\)",
    re.IGNORECASE,
)
REFS_HEADING_RE = re.compile(
    r"^##\s+(References|Bibliography|Citations)\s*$", re.MULTILINE
)
NUMBERED_REF_RE = re.compile(r"^\s*\d+[\.\)]\s+(.+)$")


def _make_query(label: str, hints: dict, source_path: Optional[Path], line: Optional[int]) -> CitationQuery:
    base = parse_citation_string(label)
    merged_hints = {**base.hints, **hints}  # explicit identifier hints win
    return CitationQuery(
        raw=label.strip(),
        hints=merged_hints,
        source_path=source_path,
        source_line=line,
    )


def parse_markdown_inline_cites(
    text: str, source_path: Optional[Path] = None,
) -> list[CitationQuery]:
    cites: list[CitationQuery] = []
    seen_spans: list[tuple[int, int]] = []
    lines = text.splitlines(keepends=True)

    def line_for_offset(offset: int) -> int:
        running = 0
        for i, ln in enumerate(lines, start=1):
            running += len(ln)
            if offset < running:
                return i
        return len(lines)

    # 1. Bracketed with identifier
    for m in INLINE_WITH_ID_RE.finditer(text):
        seen_spans.append((m.start(), m.end()))
        scheme = m.group("scheme").upper()
        id_val = m.group("id").strip()
        label = m.group("label").strip()
        if scheme == "URL":
            hints = {"url": id_val}
        elif scheme == "NBK":
            hints = {"nbk_id": id_val.upper()}
        else:
            hints = {scheme.lower(): id_val}
        cites.append(_make_query(label, hints, source_path, line_for_offset(m.start())))

    # 2. Numeric with identifier
    for m in NUMERIC_WITH_ID_RE.finditer(text):
        if any(s <= m.start() < e for s, e in seen_spans):
            continue
        seen_spans.append((m.start(), m.end()))
        scheme = m.group("scheme").upper()
        id_val = m.group("id").strip()
        if scheme == "URL":
            hints = {"url": id_val}
        elif scheme == "NBK":
            hints = {"nbk_id": id_val.upper()}
        else:
            hints = {scheme.lower(): id_val}
        cites.append(_make_query(f"[{m.group('num')}]", hints, source_path, line_for_offset(m.start())))

    # 3. Bracketed labels (Author-Year), no identifier
    for m in INLINE_LABEL_RE.finditer(text):
        if any(s <= m.start() < e for s, e in seen_spans):
            continue
        seen_spans.append((m.start(), m.end()))
        label = m.group("label").strip()
        parts = [p.strip() for p in label.split(";")]
        for part in parts:
            cites.append(_make_query(part, {}, source_path, line_for_offset(m.start())))

    return cites


def parse_references_section(text: str) -> list[CitationQuery]:
    heading = REFS_HEADING_RE.search(text)
    if not heading:
        return []
    body = text[heading.end():]
    next_h2 = re.search(r"\n##\s+", body)
    if next_h2:
        body = body[: next_h2.start()]
    cites: list[CitationQuery] = []
    for line in body.splitlines():
        m = NUMBERED_REF_RE.match(line)
        if m:
            entry = m.group(1).strip()
            cites.append(parse_citation_string(entry))
    return cites


def parse_markdown_file(path: Path) -> tuple[list[CitationQuery], list[CitationQuery]]:
    text = Path(path).read_text(encoding="utf-8")
    inline = parse_markdown_inline_cites(text, source_path=Path(path))
    refs = parse_references_section(text)
    return inline, refs
